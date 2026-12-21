"""Approve, erase, hold, re-check, suppress and close a request.

Erasing cannot be undone, so every step here is built to refuse rather than guess:

  approve  A named human (not the one who prepared the request, not a bot) types the person's email and the
           number of records they ticked. The exact plan is fingerprinted.
  erase    Searches AGAIN first. If anything new appears, or any record's plan changed, it stops and nothing is
           touched. Records the reviewer did not tick are never touched. Held records are locked down, not deleted.
  verify   Searches again, plus a wide scan of every field in each store. Anything left (other than records
           deliberately kept) fails the request back to review, and no suppression entry or closure happens.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import asdict

from app import db, retention_policy
from app.connectors import ALL_CONNECTORS
from app.connectors.base import fingerprint
from app.discovery import discover_all, find_all, run_discovery

RESERVED_APPROVERS = {"mailbox-bot", "auto-policy", "operator", "local-operator", "claude-assist", "automation"}


class StepError(Exception):
    """Raised when a step is attempted out of order, or a safety check fails."""


def _require(req, *statuses):
    if req is None:
        raise StepError("request not found")
    if req["status"] not in statuses:
        raise StepError(f"request is '{req['status']}', this step needs: {', '.join(statuses)}")


def _digits_of(p) -> str:
    import re
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else ""


def plan_fingerprint(items) -> str:
    """Fingerprint of what a person approved: every ticked record and what will happen to it."""
    lines = sorted(f"{i['pointer']}|{i['action']}" for i in items if i["include_item"])
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:24]


def plan_summary(conn, rid: int) -> dict:
    rows = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    out = {"delete": 0, "redact": 0, "hold": 0, "low_confidence": 0}
    for r in rows:
        out[r["action"] or "delete"] = out.get(r["action"] or "delete", 0) + 1
        if r["confidence"] == "low":
            out["low_confidence"] += 1
    return out


def verified_event(conn, rid: int):
    """The audit row of the identity check, or None. Searching never needs it; holding, deleting and handing over do."""
    return conn.execute("SELECT * FROM audit_events WHERE request_id = ? AND action = 'identity_verified' ORDER BY id DESC LIMIT 1",
                        (rid,)).fetchone()


def is_verified(conn, rid: int) -> bool:
    return verified_event(conn, rid) is not None


def verify_identity(conn, rid: int, actor: str, method: str) -> None:
    """A person records how they checked it is really the requester. Allowed before or after the search (searching is
    read-only and needs no identity check); required before approval, and before an access request is handed over."""
    req = db.get_request(conn, rid)
    _require(req, "received", "discovered")
    if is_verified(conn, rid):
        raise StepError("identity is already recorded as checked")
    if not method.strip():
        raise StepError("say how identity was checked")
    if req["status"] == "received":
        db.set_status(conn, rid, "verified")
    db.audit(conn, rid, actor, "identity_verified", {"method": method.strip()[:200]})
    conn.commit()


from app import settings  # noqa: E402

BULK_LIMIT = settings.get("bulk_limit")   # ticking more records than this needs a second, different approver
MIN_REASON = settings.get("min_reason")


def guard_status(conn, rid: int) -> dict:
    """What the approver must acknowledge before the final click. Used by the review page and by approve()."""
    import json
    items = conn.execute("SELECT confidence FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    weak = not any(i["confidence"] == "high" for i in items)   # nothing matched the sender's own address strongly
    ev = conn.execute("SELECT detail FROM audit_events WHERE request_id = ? AND action = 'jump_ran' ORDER BY id DESC LIMIT 1",
                      (rid,)).fetchone()
    st = json.loads(ev["detail"]) if ev and ev["detail"] else {}
    gaps = []
    if st.get("capped"):
        gaps.append("the search hit its cap, so more records may exist than are listed")
    if st.get("too_common"):
        gaps.append(f"{st['too_common']} identifier(s) were on too many different people to follow, so records reached only that way are missing")
    if st.get("unsearched"):
        gaps.append(f"part of a store could not be searched, so its records are not listed: {st['unsearched']}")
    if st.get("too_short"):
        gaps.append("a name or address given was too short to search safely")
    return {"weak_identity": weak, "gaps": gaps, "bulk_limit": BULK_LIMIT, "notes": list(st.get("notes", [])),
            "notice": "Names inside free text are not searched, and redaction removes emails and phone numbers, not names."}


def approve(conn, rid: int, approver: str, prepared_by: str, typed_email: str = "",
            include_ids: list[int] | None = None, confirm_count: int | None = None,
            reason: str = "", ack_gaps: bool = False, second_approver: str = "", confirmed_by: str = "typed") -> None:
    """The final human click. A refused approval is written to the audit log too (who tried, and why it was refused)."""
    try:
        _approve(conn, rid, approver, prepared_by, typed_email, include_ids, confirm_count, reason, ack_gaps, second_approver,
                 confirmed_by)
    except StepError as e:
        db.audit(conn, rid, (approver or "").strip().lower() or "unknown", "approval_refused",
                 {"why": str(e)[:240], "confirmed_by": confirmed_by, "ticked": len(include_ids or [])})
        conn.commit()
        raise


def _approve(conn, rid: int, approver: str, prepared_by: str, typed_email: str = "",
             include_ids: list[int] | None = None, confirm_count: int | None = None,
             reason: str = "", ack_gaps: bool = False, second_approver: str = "", confirmed_by: str = "typed") -> None:
    """The final human click. Nothing is deleted until this succeeds, and only the ticked records can ever be."""
    req = db.get_request(conn, rid)
    _require(req, "discovered")
    if req["request_type"] != "erasure":
        raise StepError("only erasure requests are approved for deletion")
    if not is_verified(conn, rid):
        raise StepError("check the person's identity first (record how above): a search needs no check, but nothing is held or deleted without one")
    approver = approver.strip().lower()
    if not approver or approver == prepared_by.strip().lower() or approver in RESERVED_APPROVERS:
        raise StepError("the approver must be a named person, different from the one who prepared the request")
    allowed = {a.strip().lower() for a in os.environ.get("ERASURE_DESK_APPROVERS", "").split(",") if a.strip()}
    if allowed and approver not in allowed:
        raise StepError("this person is not on the approvers list (ERASURE_DESK_APPROVERS)")
    if typed_email.strip().lower() != req["email"]:
        raise StepError("type the person's email exactly as shown to confirm who is being erased")

    items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    if any(i["action"] == "show" for i in items):
        raise StepError("this request was searched as an access request (nothing to delete): search again now that it is an erasure request")
    ids = {i["id"] for i in items}
    chosen = set(include_ids or [])
    if not chosen <= ids:
        raise StepError("tick only records that belong to this request")
    if not chosen:
        raise StepError("nothing is ticked")
    if confirm_count != len(chosen):
        raise StepError(f"you ticked {len(chosen)} records; type that number to confirm")
    # Guardrails. Each one refuses rather than guesses.
    g = guard_status(conn, rid)
    low_ticked = [i for i in items if i["id"] in chosen and i["confidence"] == "low"]
    if (g["weak_identity"] or low_ticked) and len(reason.strip()) < MIN_REASON:
        raise StepError("this plan rests on uncertain matches" + (" and nothing matched the sender's own address" if g["weak_identity"] else "")
                        + f": write at least {MIN_REASON} characters on how you confirmed it is the same person (for example: called back, ID checked)")
    if g["gaps"] and not ack_gaps:
        raise StepError("the search has gaps you must acknowledge: " + "; ".join(g["gaps"]))
    second = second_approver.strip().lower()
    if len(chosen) > BULK_LIMIT:
        allowed2 = {a.strip().lower() for a in os.environ.get("ERASURE_DESK_APPROVERS", "").split(",") if a.strip()}
        if (not second or second in (approver, prepared_by.strip().lower()) or second in RESERVED_APPROVERS
                or (allowed2 and second not in allowed2)):
            raise StepError(f"more than {BULK_LIMIT} records are ticked: a second approver, a different named person, must also sign")
    for i in items:
        conn.execute("UPDATE manifest_items SET include_item = ? WHERE id = ?", (1 if i["id"] in chosen else 0, i["id"]))
    items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    fp = plan_fingerprint(items)
    counts: dict[str, int] = {}
    for i in items:
        if i["include_item"]:
            counts[i["action"]] = counts.get(i["action"], 0) + 1
    conn.execute("UPDATE requests SET approved_hash = ?, approved_by = ?, needs_attention = NULL WHERE id = ?",
                 (fp, approver, rid))
    db.set_status(conn, rid, "approved")
    db.audit(conn, rid, approver, "erasure_approved",
             {"plan": fp, "records": counts, "not_ticked": len(items) - len(chosen), "low_confidence_ticked": len(low_ticked),
              "weak_identity": g["weak_identity"], "reason": reason.strip()[:300] or None, "gaps_acknowledged": bool(g["gaps"]),
              "second_approver": second or None, "confirmed_by": confirmed_by})
    conn.commit()


def _fresh_plan(req, connectors):
    """Searches every store again (direct AND jumping search) and plans each finding exactly as discovery would."""
    fresh = {}
    findings, _ = find_all(list(connectors.values()), req)
    for f in findings:
        d = asdict(f)
        d["action"] = retention_policy.planned_action(d["action"], d["retention_class"])
        fresh[d["pointer"]] = d
    return fresh


def _known_names(req, connectors) -> set:
    """Names on the person's own records (and any the person gave us), used only to spot a name left in redacted text."""
    from app.matching import normalise
    ids = {normalise(i) for i in db.identifiers(req)}
    names = set(db.seeds(req)["names"])
    for c in connectors.values():
        for r in c.iter_records():
            if any(normalise(e) in ids for e in r.emails):
                names.update(n for n in r.names if n)
    return {n for n in names if n.strip()}


def _name_in(text: str, names) -> bool:
    from app.matching import words
    have = set(words(text))
    joined = " ".join(words(text))
    for n in names:
        ws = [w for w in words(n) if not w.isdigit()]
        if ws and " ".join(ws) in joined:
            return True
        if any(len(w) >= 3 and w in have for w in ws):
            return True
    return False


def _name_check(conn, rid, req, connectors, names=None) -> int:
    """Redaction removes emails and phone numbers, not names. Flag every redacted text that may still name the person."""
    names = names if names is not None else _known_names(req, connectors)
    n = 0
    for it in conn.execute("SELECT * FROM manifest_items WHERE request_id = ? AND result = 'redacted'", (rid,)).fetchall():
        c = connectors.get(it["store"])
        try:
            fields = c.peek(it["pointer"], ["body", "description"]) if c else {}
        except Exception:
            continue
        if fields and _name_in(" ".join(str(v) for v in fields.values()), names):
            conn.execute("UPDATE manifest_items SET note = ? WHERE id = ?",
                         ("the person's name may still be in this text: edit it by hand", it["id"]))
            n += 1
    if n:
        db.audit(conn, rid, "name-check", "name_left_in_text", {"records": n})
        db.flag(conn, rid, f"{n} redacted record(s) may still contain the person's name: edit them by hand")
    return n


def erase(conn, rid: int, actor: str, connectors=None) -> dict:
    connectors = {c.name: c for c in (connectors if connectors is not None else ALL_CONNECTORS)}
    req = db.get_request(conn, rid)
    _require(req, "approved")
    items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    if plan_fingerprint(items) != req["approved_hash"]:
        raise StepError("the plan no longer matches what was approved; approve again")

    def abort(reason: str):
        db.audit(conn, rid, actor, "erase_aborted", {"reason": reason})
        db.set_status(conn, rid, "discovered")  # back to review; nothing has been changed
        conn.commit()
        raise StepError(f"stopped before changing anything: {reason}")

    # 1. Safety check: search again. Anything new, or any change in plan, means the human saw a different picture.
    fresh = _fresh_plan(req, connectors)
    seen = {i["pointer"] for i in items}
    new = sorted(set(fresh) - seen)
    if new:
        abort(f"{len(new)} record(s) appeared since the plan was shown: {', '.join(new[:3])}")
    for i in items:
        if i["include_item"] and i["pointer"] in fresh and fresh[i["pointer"]]["action"] != i["action"]:
            abort(f"the plan for {i['pointer']} changed from {i['action']} to {fresh[i['pointer']]['action']}")

    # Taken BEFORE acting: a minimal held copy no longer carries the person's emails or names.
    pre_recs = {r.pointer: r for c in connectors.values() for r in c.iter_records()}
    pre_names = _known_names(req, connectors)
    pre_owner_emails = []
    for it in items:
        r = pre_recs.get(it["pointer"])
        if it["include_item"] and it["action"] != "redact" and r:
            for em in r.emails:
                em = (em or "").strip().lower()
                if "@" in em and em not in pre_owner_emails:
                    pre_owner_emails.append(em)

    # 2a. Ad platforms: take the person off the HubSpot ad-sync lists FIRST (or the next sync re-adds them), and open a
    #     tracked manual task per platform. Done before the records change, while list memberships can still be read.
    from app import ad_audiences
    ad_audiences.handle_sources(conn, rid, items, connectors)

    # 2. Act, only on records a person ticked. Stores that can act on many records in one call (HubSpot batch archive
    #    and batch update) do their deletes and redactions first; everything else goes one record at a time.
    batched: dict[str, str] = {}
    groups: dict[str, list] = {}
    for it in items:
        c = connectors.get(it["store"])
        if (it["include_item"] and it["pointer"] in fresh and it["action"] in ("delete", "redact") and c is not None
                and c.can_erase and hasattr(c, "erase_many")):
            groups.setdefault(it["store"], []).append((it["pointer"], it["action"]))
    for store, lst in groups.items():
        try:
            batched.update(connectors[store].erase_many(lst, db.identifiers(req), req["phone"]))
        except PermissionError:
            pass   # the per-record path below records these as manual tasks
        except Exception as e:   # fall back to one at a time; that path reports each failure
            db.audit(conn, rid, actor, "batch_failed", {"store": store, "error": type(e).__name__})
    counts: dict[str, int] = {}
    failures = 0
    for it in items:
        c = connectors.get(it["store"])
        if not it["include_item"]:
            result = "skipped_by_reviewer"
        elif it["pointer"] not in fresh:
            result = "already_gone"
        elif it["pointer"] in batched and it["action"] != "hold":
            result = batched[it["pointer"]]
        elif c is None or not c.can_erase:
            result = "manual_task"  # a person must do this one by hand
        else:
            try:
                if it["action"] == "hold":
                    result = c.lock(it["pointer"], req["email"], it["hold_until"])
                    if result in ("held", "manual_task"):
                        # Every held record is tracked in the holds table with its date, whether or not the store could
                        # lock it: the timer then deletes it (or raises a manual task) on that date.
                        locked = result == "held"
                        conn.execute(
                            "INSERT INTO holds (request_id, store, pointer, retention_class, basis, held_at, hold_until, status, restricted) "
                            "VALUES (?,?,?,?,?,?,?,'held',?)",
                            (rid, it["store"], it["pointer"], it["retention_class"],
                             retention_policy.basis(it["retention_class"]), db.now(), it["hold_until"], 1 if locked else 0))
                        if not locked:
                            result = "held"
                            conn.execute("UPDATE manifest_items SET note = ? WHERE id = ?",
                                         (f"{it['store']} cannot lock this kind of record: it stays as it is, still visible there, "
                                          f"until {it['hold_until']}, when the timer deletes it", it["id"]))
                else:
                    result = "redacted"
                    saw_manual = changed_any = False
                    for ident in db.identifiers(req):  # take out the email and every confirmed alias
                        r = c.erase(it["pointer"], it["action"], ident, req["phone"])
                        if r == "not_found":
                            result = r
                            break
                        if it["action"] != "redact":
                            result = r
                            break
                        saw_manual |= r == "manual_task"
                        changed_any |= r == "redacted"
                    if it["action"] == "redact" and result == "redacted" and saw_manual and not changed_any:
                        result = "manual_task"   # nothing in the text could be removed by address or number: a person edits it
            except PermissionError:
                result = "manual_task"
            except Exception as e:  # never let one failure hide the rest, and never claim success
                result = "failed"
                failures += 1
                db.audit(conn, rid, actor, "item_failed", {"pointer": it["pointer"], "error": type(e).__name__})
        conn.execute("UPDATE manifest_items SET result = ? WHERE id = ?", (result, it["id"]))
        counts[result] = counts.get(result, 0) + 1
    db.audit(conn, rid, actor, "erase_ran", counts)
    # Steps a connector could not do itself (e.g. HubSpot's email opt-out) become tracked tasks; close waits for them.
    from app import ad_audiences as _tasks
    for c in connectors.values():
        for key in (getattr(c, "take_followups", None) or (lambda: []))():
            _tasks.add_extra(conn, rid, key)
    conn.commit()
    if failures:
        raise StepError(f"{failures} record(s) failed; nothing is closed. Fix the cause and run erase again (it is safe to repeat)")

    _name_check(conn, rid, req, connectors, pre_names)

    for c in connectors.values():   # stores whose search lags their writes (HubSpot) wait a moment before the re-check
        if hasattr(c, "settle"):
            c.settle()

    # 3. Verify: search again AND scan every field in each store. Only deliberate leftovers may remain.
    kept = {i["pointer"] for i in conn.execute("SELECT pointer FROM manifest_items WHERE request_id = ? AND result IN "
                                               "('manual_task','skipped_by_reviewer','held')", (rid,))}
    kept |= {r["pointer"] for r in conn.execute("SELECT pointer FROM holds WHERE request_id = ?", (rid,))}  # held earlier
    idents = db.identifiers(req)
    now_found, st = find_all(list(connectors.values()), req)
    # A record redacted a moment ago may now match only weakly (it still NAMES the person): that is what the name check
    # flags for a human, not a failure of this erase. Strong matches in a record we redacted still count.
    redacted = {r["pointer"] for r in conn.execute("SELECT pointer FROM manifest_items WHERE request_id = ? AND result = 'redacted'", (rid,))}
    left = [f.pointer for f in now_found if not (f.confidence == "low" and f.pointer in redacted)]
    # A phone that sits on many different people (a switchboard) says nothing about this person: do not scan on it.
    scan_phone = None if _digits_of(req["phone"]) in st.get("common_phones", []) else req["phone"]
    left += [p for c in connectors.values() for ident in idents for p in c.leftover_scan(ident, scan_phone)]
    base = lambda p: p.split("#")[0]  # noqa: E731  (a part of a record, e.g. '#assignee', counts as the record)
    kept_base = {base(p) for p in kept}
    left = sorted({p for p in left if base(p) not in kept_base})
    if left:
        db.audit(conn, rid, actor, "verify_failed", {"still_found": len(left), "examples": left[:5]})
        db.set_status(conn, rid, "discovered")
        conn.commit()
        raise StepError(f"{len(left)} record(s) still found after erase ({', '.join(left[:3])}); review and approve again")
    db.audit(conn, rid, actor, "verify_passed", {"kept_on_purpose": len(kept)})

    # 4. Suppression: keep only hashes so the person is not imported again.
    owner_emails = [em for em in pre_owner_emails if em not in idents]
    entries = [("email", a) for a in idents + owner_emails] + ([("phone", req["phone"])] if req["phone"] else [])
    for kind, value in entries:
        conn.execute("INSERT OR IGNORE INTO suppression (value_hash, kind, request_id, added_at) VALUES (?,?,?,?)",
                     (fingerprint(value), kind, rid, db.now()))
    db.audit(conn, rid, actor, "suppression_added", {"entries": len(entries)})
    db.set_status(conn, rid, "erased")
    conn.commit()
    return counts


def close(conn, rid: int, actor: str) -> None:
    req = db.get_request(conn, rid)
    if req is not None and req["request_type"] == "access":
        _require(req, "discovered")  # access requests close once the person has the list
        if not is_verified(conn, rid):
            raise StepError("check the person's identity before handing over what we hold, then close")
    else:
        _require(req, "erased")
        from app import ad_audiences
        n_open = ad_audiences.open_count(conn, rid)
        if n_open:
            raise StepError(f"{n_open} manual task(s) are still open (ad platforms, HubSpot email opt-out): "
                            "record each one before closing")
    held = conn.execute("SELECT COUNT(*) FROM holds WHERE request_id = ? AND status = 'held'", (rid,)).fetchone()[0]
    db.set_status(conn, rid, "closed")
    db.audit(conn, rid, actor, "request_closed", {"records_still_held": held})
    conn.commit()


def is_suppressed(conn, value: str) -> bool:
    return conn.execute("SELECT 1 FROM suppression WHERE value_hash = ?", (fingerprint(value),)).fetchone() is not None


__all__ = ["StepError", "verify_identity", "run_discovery", "approve", "erase", "close", "is_suppressed",
           "plan_summary", "plan_fingerprint"]
