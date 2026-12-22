"""The audit trail as people read it: what was done, by whom, where, how and with what result.

Built from the append-only audit_events table (see app/db.py). Nothing here changes it. Only known fields of an event are
ever shown, record types are named in plain words, and free text is masked, so no personal data or secret reaches the
screen or the CSV export.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re

from app import db, holds, wording
from app.pii import _EMAIL, mask_pii

STORES = {"hubspot": "HubSpot", "clickup": "ClickUp", "smartlead": "Smartlead", "praxis": "Praxis", "billing": "Billing"}

ACTIONS = {
    "request_received": "Request received", "search_terms_given": "More search details given", "seeds_set": "Search details saved",
    "alias_added": "Another email address added", "email_found_from_details": "Email found from the details",
    "discovery_ran": "Store searched", "jump_ran": "Search finished", "search_incomplete": "Search incomplete",
    "search_incomplete_cleared": "Search completed on retry", "parent_hold_extended": "Hold dates aligned",
    "type_set": "Request type set", "type_suggested": "Request type suggested", "plan_shown": "Plan shown",
    "identity_verified": "Identity confirmed", "approval_refused": "Approval refused", "erasure_approved": "Erasure approved",
    "step_refused": "Step refused", "erase_aborted": "Erase stopped, nothing changed", "vault_copy_failed": "Vault copy failed",
    "vault_copies_made": "Vault copies made", "moved_to_vault": "Record moved to the vault", "record_handled": "Record erased or held",
    "batch_failed": "Batch step failed", "item_failed": "Record could not be erased", "erase_ran": "Erase finished",
    "vault_check_failed": "Vault copy could not be read", "verify_failed": "Re-check failed",
    "verify_passed": "Re-check passed", "suppression_added": "Added to the do-not-import list", "request_closed": "Request closed",
    "needs_attention": "Flagged for a person", "attention_cleared": "Flag cleared", "record_viewed": "Record looked at",
    "hold_extended": "Hold extended", "hold_frozen": "Hold frozen", "hold_unfrozen": "Hold unfrozen",
    "hold_expired_deleted": "Held record deleted on its date", "hold_due_manual": "Held record due, delete by hand",
    "hold_migrated_to_vault": "Held record moved to the vault", "vault_access_requested": "Vault access requested",
    "vault_access_approved": "Vault access approved", "vault_access_denied": "Vault access denied",
    "vault_access_expired": "Vault access expired", "vault_record_read": "Vault record read",
    "ad_audiences_prepared": "Ad audiences handled", "manual_task_opened": "Manual task opened",
    "manual_task_recorded": "Manual task recorded", "follow_up_email_received": "Follow-up email received",
    "held_for_review": "Held for review", "nothing_held": "Nothing found", "mailbox_polled": "Mailbox checked",
    "restore_replay_ran": "Restore replay run", "scan_ran": "Repo scan run", "demo_reset": "Demo data reset",
    "signed_in": "Name entered", "holds_run": "Due held records run",
    "mailbox_checked": "Mailbox check pressed", "audit_exported": "Audit trail exported", "log_sealed": "Tamper check started",
}

REFUSED = {"approval_refused", "step_refused"}
FAILED = {"erase_aborted", "vault_copy_failed", "batch_failed", "item_failed", "vault_check_failed", "verify_failed",
          "search_incomplete", "needs_attention", "vault_access_denied"}

PLAN = {"delete": "Delete", "redact": "Redact (take out email and phone)", "hold": "Hold for the legal period",
        "show": "Show only"}
RESULT = {"deleted": "Deleted", "archived_recoverable": "Archived (recoverable in the store)", "redacted": "Redacted",
          "held": "Held in place", "vaulted": "Moved to the vault", "already_gone": "Already gone", "not_found": "Not found",
          "skipped_by_reviewer": "Not erased (unticked)", "manual_task": "To be done by hand", "failed": "Failed",
          "vault_failed": "Failed: not removed", "vault_delete_failed": "Failed: copied but not removed"}
CONFIRMED_BY = {"hold": "press and hold", "checkbox": "checkbox", "typed": "typed confirmation"}

# The request's milestones, in order: (label, the actions that mean it happened)
STAGES = [("Received", {"request_received"}), ("Searched", {"jump_ran"}), ("Plan shown", {"plan_shown"}),
          ("Approved", {"erasure_approved"}), ("Erased", {"erase_ran"}), ("Re-checked", {"verify_passed", "verify_failed"}),
          ("Closed", {"request_closed"})]


# token shapes the shared redactor does not know, and anything written after "key", "token" or "password"
_TOKEN = re.compile(r"\b(?:sk|pk|rk|ghp|gho|xox[abp]|pat)[-_][A-Za-z0-9_\-]{8,}|\bAKIA[0-9A-Z]{12,}|\b(?=[A-Za-z_\-]*\d)[A-Za-z0-9_\-]{32,}\b")
_LABELLED = re.compile(r"\b(password|passwd|pwd|secret|token|api[ _-]?key)\b(\s*(?:is|=|:)\s*)\S+", re.IGNORECASE)


def _terms(req) -> list[str]:
    """Everything we know identifies the requester, so it can be blanked out of free text."""
    if req is None:
        return []
    out = [*db.identifiers(req), req["phone"] or ""]
    s = db.seeds(req)
    out += s["names"] + s["addresses"] + [str(d.get("value") or "") for d in s["details"]]
    for name in list(s["names"]):
        out += name.split()
    for email in db.identifiers(req):
        out += re.split(r"[._+\-]+", email.split("@")[0])
    return sorted({t for t in out if len(t.strip()) >= 3}, key=len, reverse=True)


def mask(text, terms=()) -> str:
    """Blanks keys, passwords, phone numbers and the requester's name. Email addresses stay: the desk is asked to show them."""
    text = str(text or "")
    emails: list[str] = []

    def keep(m):
        emails.append(m.group(0))
        return f"\x00{len(emails) - 1}\x00"

    text = _EMAIL.sub(keep, text)
    for t in terms:
        text = re.sub(re.escape(t), "[their details]", text, flags=re.IGNORECASE)
    text = _LABELLED.sub(r"\1\2[secret]", _TOKEN.sub("[secret]", text))
    text = mask_pii(text) if text else ""
    return re.sub("\x00(\\d+)\x00", lambda m: emails[int(m.group(1))], text)


def _actor(name: str) -> str:
    """Staff names are the point of an audit trail."""
    return "no name recorded" if name in ("operator", "") else name


def person_label(req) -> str:
    """Short form for headings and the filter: the email address, or else the name."""
    return (req["email"] or "").strip() or ", ".join(db.seeds(req)["names"]) or "No email given"


def full_person(req) -> str:
    """Whose data it is, in full: an audit record has to say so."""
    names = ", ".join(db.seeds(req)["names"])
    return " · ".join(x for x in (names, req["email"] or "", "" if req["email"] else req["phone"] or "") if x) or "Not given"


LEGAL = {"personal_data": "Law: keep 1 year (DPDP Rule 8(3))", "processing_log": "Law: keep logs 1 year (DPDP Rules 6, 8(3))",
         "billing": "Law: keep 8 years (Companies Act)", "tax": "Law: keep 8 years (Companies Act, Income-tax Act)"}


def _reason(action: str, d: dict, item, req, how_said: str, terms) -> str:
    """Why this was done."""
    said = "; ".join(mask(d[k], terms) for k in ("why", "reason", "note", "proof", "basis") if d.get(k))
    kind = req["request_type"] if req is not None else ""
    asked = {"erasure": "they asked for their data to be erased", "access": "they asked what we hold on them"}.get(kind, "")
    if d.get("result") == "skipped_by_reviewer":
        return "Unticked by the approver, so left alone"
    if action in ("record_handled", "moved_to_vault", "item_failed", "vault_copy_failed") and item is not None:
        plan = d.get("plan") or item["action"]
        if plan == "redact":
            return "Others' details are in it, so only theirs come out"
        if plan == "hold":
            return LEGAL.get(item["retention_class"], "The law says to keep it")
        if plan == "delete":
            return "No need to keep it" + (" (departs from Rule 8(3), confirm with counsel)"
                                           if item["retention_class"] == "erase_now" else "")
    if action == "request_received":
        given = mask(d.get("asked_because"), terms)
        return given or (asked[:1].upper() + asked[1:] if asked else "A request was made") + " (no further reason typed)"
    if action == "erasure_approved":
        return said or (f"Identity confirmed ({how_said}), so the plan could go ahead" if how_said else "The plan was approved")
    if said:
        return said
    fixed = {"discovery_ran": "To find what we hold, because " + asked if asked else "",
             "jump_ran": "To find what we hold, because " + asked if asked else "",
             "identity_verified": "Identity must be confirmed before anything is held or deleted",
             "erase_ran": "Carrying out the approved plan", "vault_copies_made": "A copy is kept for the legal period",
             "verify_passed": "To confirm nothing was left behind", "verify_failed": "To confirm nothing was left behind",
             "suppression_added": "So they are not imported again", "request_closed": "All steps were finished",
             "plan_shown": "So a person can check before approving", "record_viewed": "To check the record",
             "hold_expired_deleted": "Its hold date passed", "signed_in": "So their steps carry their name",
             "audit_exported": "To give the trail to someone else", "log_sealed": "Tamper check added to the desk"}
    return fixed.get(action) or (f"Part of the request: {asked}" if asked else "Desk upkeep")


def person_key(req) -> str:
    basis = (req["email"] or "").strip().lower() or f"request-{req['id']}"
    return hashlib.sha256(basis.encode()).hexdigest()[:12]


def _record(pointer: str, record_type: str, terms) -> tuple[str, str, str]:
    """(store, what it is, record ID) from a pointer such as hubspot:contact/123."""
    store, _, rest = (pointer or "").partition(":")
    kind, _, ref = rest.partition("/")
    rtype = record_type or kind.rstrip("s")
    what = wording.KINDS.get(rtype, (rtype.replace("_", " ").capitalize(), []))[0]
    ref = ref.split("#")[0]
    if ref and (not re.fullmatch(r"[\w\-]+", ref) or any(t.lower() in ref.lower() for t in terms)):
        ref = "id-" + hashlib.sha256(ref.encode()).hexdigest()[:10]
    return store, what, ref


def _load(detail) -> dict:
    try:
        d = json.loads(detail) if detail else {}
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _describe(action: str, d: dict, item, identity: str, terms) -> dict:
    """what / store / record / how / result for one event, from its known fields only."""
    what, store, record, how, result = "", d.get("store") or "", "", [], ""
    say = lambda key, label: how.append(f"{label}: {mask(d[key], terms)}") if d.get(key) else None  # noqa: E731
    if d.get("pointer"):
        rtype = d.get("type") or (item["record_type"] if item else "")
        store, what, record = _record(d["pointer"], rtype, terms)
        matched = d.get("matched_on") or (item["matched_on"] if item else "")
        if action in ("record_handled", "moved_to_vault", "item_failed", "vault_copy_failed"):
            if matched:
                how.append("Matched: " + wording.FOUND.get(matched, "Linked to them").lower())
            plan = d.get("plan") or (item["action"] if item else "")
            if plan:
                how.append("Plan: " + PLAN.get(plan, plan))
            if identity:
                how.append("Identity: " + identity)
    if action == "request_received":
        what = f"{str(d.get('type', '')).capitalize()} request"
        how.append("Came in by " + {"dashboard": "the dashboard", "dpo_email": "email to the DPO",
                                    "self_service": "self service"}.get(d.get("channel"), str(d.get("channel", ""))))
    elif action == "discovery_ran":
        what, result = "Records", f"{d.get('found', 0)} found"
    elif action == "identity_verified":
        how.append("Identity confirmed by: " + mask(d.get("method"), terms))
        result = "Confirmed"
    elif action == "erasure_approved":
        counts = d.get("records") or {}
        what = ", ".join(f"{n} to {k}" for k, n in counts.items()) if isinstance(counts, dict) else ""
        if identity:
            how.append("Identity: " + identity)
        if d.get("confirmed_by"):
            how.append("Approved by " + CONFIRMED_BY.get(d["confirmed_by"], d["confirmed_by"]))
        say("reason", "Note")
        say("second_approver", "Second approver")
        if d.get("not_ticked"):
            how.append(f"{d['not_ticked']} left unticked")
        if d.get("low_confidence_ticked"):
            how.append(f"{d['low_confidence_ticked']} possible matches ticked")
        result = "Approved"
    elif action == "plan_shown":
        what = f"{d.get('records', 0)} records"
    elif action == "moved_to_vault" or action == "hold_migrated_to_vault":
        how.append(f"Encrypted copy kept until {d.get('until')}")
        result = "Moved to the vault" + (", archived in the store" if d.get("store_result") == "archived_recoverable" else
                                         ", removed from the store")
    elif action == "record_handled":
        result = RESULT.get(d.get("result"), d.get("result") or "")
    elif action == "vault_copies_made":
        what, result = f"{d.get('records', 0)} records", "Copied"
        say("mode", "Copy")
    elif action == "erase_ran":
        result = ", ".join(f"{n} {RESULT.get(k, k).lower()}" for k, n in d.items() if isinstance(n, int))
    elif action == "verify_passed":
        result = (f"Passed: {d.get('moved_to_vault', 0)} in the vault, {d.get('held_in_place', 0)} held in place, "
                  "nothing else left")
    elif action == "verify_failed":
        result = f"{d.get('still_found', 0)} still found"
    elif action == "suppression_added":
        what, result = "Scrambled identifiers only", f"{d.get('entries', 0)} added"
    elif action == "request_closed":
        result = f"Closed, {d.get('records_still_held', 0)} still held"
    elif action == "record_viewed":
        result = "Shown" if d.get("found") else "Not there"
    elif action == "step_refused":
        what = str(d.get("step", ""))
    elif action == "audit_exported":
        what, result = f"{d.get('rows', 0)} rows", "Downloaded as CSV"
    elif action == "log_sealed":
        what = f"{d.get('earlier_events', 0)} earlier entries"
    for key, label in (("why", "Why"), ("reason", "Reason"), ("note", "Note"), ("proof", "Proof"), ("basis", "Legal basis"),
                       ("error", "Error"), ("not_searched", "Not searched")):
        if action != "erasure_approved":
            say(key, label)
    if action in ("hold_extended",):
        how.append(f"From {d.get('from')} to {d.get('to')}")
    for key, label in (("platform", "Platform"), ("outcome", "Outcome"), ("task", "Task"), ("kind", "Kind"),
                       ("scope", "Fields asked"), ("granted", "Fields allowed"), ("class", "Kept as")):
        say(key, label)
    if d.get("fields_returned"):
        how.append(f"{len(d['fields_returned'])} fields returned")
    return {"what": what, "store": store, "record": record, "how": "; ".join(how), "result": result}


def rows(conn, request=None, person="", store="", action="", approver="") -> list[dict]:
    """Every audit entry that fits the filters, newest first."""
    reqs = {r["id"]: r for r in conn.execute("SELECT * FROM requests")}
    terms = {rid: _terms(r) for rid, r in reqs.items()}
    items = {(i["request_id"], i["pointer"]): i for i in conn.execute("SELECT * FROM manifest_items")}
    identity: dict = {}
    opened: dict = {}   # request -> who opened it
    running: dict = {}  # request -> who approved, while the erase that the approval started is running
    out = []
    for e in conn.execute("SELECT * FROM audit_events ORDER BY id"):
        rid, d = e["request_id"], _load(e["detail"])
        req, t = reqs.get(rid), terms.get(rid, [])
        if e["action"] == "identity_verified":
            identity[rid] = mask(d.get("method"), t)
        x = _describe(e["action"], d, items.get((rid, d.get("pointer"))), identity.get(rid, ""), t)
        keyboard = d.get("signed_in") or (e["actor"] if e["actor"] != "operator" else "")
        if e["action"] == "request_received":
            opened[rid] = keyboard.casefold()
        notes = [x["how"]] if x["how"] else []
        if e["action"] == "erasure_approved" and keyboard and opened.get(rid) == keyboard.casefold():
            notes.append("The same person opened and approved this request")
        if d.get("signed_in"):
            notes.append("At the keyboard: " + _actor(d["signed_in"]))
        approver_name = (req["approved_by"] or "") if req is not None else ""
        who, trigger, written = _actor(e["actor"]), d.get("trigger", ""), ""
        by_approval = (d.get("added_later") and approver_name) or (running.get(rid) if e["actor"] == "operator" else "")
        if not d.get("signed_in") and by_approval:
            who = f"{by_approval} (by approving)"
        if not trigger:   # entries from before the desk noted the button: read it from the order of the log
            if by_approval:
                trigger = f"Approval by {by_approval}"
            elif e["actor"] in ("hold-timer", "vault-timer"):
                trigger = "The timer"
            elif e["action"] == "log_sealed":
                trigger = "First start with the tamper check"
            elif req is not None:
                trigger = {"request_received": "New request from " + {"dpo_email": "an email to the DPO"}.get(
                               req["channel"], "the " + str(req["channel"])),
                           "identity_verified": "Identity check recorded", "erasure_approved": "Approve pressed",
                           "request_closed": "Close request pressed"}.get(e["action"], "New request")
            if trigger:
                trigger += " (inferred)"
        if d.get("added_later"):
            written = e["at"]
            notes.append("Added to the log afterwards, from the request's own records")
        if e["action"] == "erasure_approved":
            running[rid] = _actor(e["actor"])
        elif e["action"] in ("suppression_added", "erase_aborted", "verify_failed"):
            running.pop(rid, None)
        item = items.get((rid, d.get("pointer")))
        reason = _reason(e["action"], d, item, req, identity.get(rid, ""), t)
        x["how"] = "; ".join(notes)
        status = ("refused" if e["action"] in REFUSED else
                  "failed" if e["action"] in FAILED or str(d.get("result", "")).endswith("failed") else "ok")
        out.append({"id": e["id"], "at": d.get("happened_at") or e["at"], "written": written, "request": rid, "who": who,
                    "reason": reason, "trigger": trigger,
                    "approver": _actor(req["approved_by"] or "") if req is not None else "",
                    "person": full_person(req) if req is not None else "", "person_key": person_key(req) if req is not None else "",
                    "action": e["action"], "action_label": ACTIONS.get(e["action"], e["action"].replace("_", " ").capitalize()),
                    "status": status, **x, "result": x["result"] or {"refused": "Refused", "failed": "Failed"}.get(status, "")})
    wanted = str(request or "").strip().lstrip("#")
    out = [r for r in out
           if (not wanted or str(r["request"]) == wanted) and (not person or r["person_key"] == person)
           and (not store or r["store"] == store) and (not action or r["action"] == action)
           and (not approver or r["approver"] == approver)]
    hashes = dict(conn.execute("SELECT event_id, hash FROM audit_chain").fetchall())
    for r in out:
        r["hash"] = hashes.get(r["id"], "")
        r["store_name"] = STORES.get(r["store"], r["store"].capitalize())
    return sorted(out, key=lambda r: (r["at"], r["id"]), reverse=True)


def add_missing_records(conn) -> int:
    """Erasures run before each record got its own line: append those lines now, from the request's records, marked as
    added later and carrying the time the erase really ran. Nothing already in the log is touched."""
    added = 0
    for ran in conn.execute("SELECT * FROM audit_events WHERE action = 'erase_ran' ORDER BY id").fetchall():
        rid = ran["request_id"]
        logged = {r[0] for r in conn.execute(
            "SELECT json_extract(detail, '$.pointer') FROM audit_events WHERE request_id = ? AND action IN "
            "('record_handled', 'moved_to_vault')", (rid,))}
        for i in conn.execute("SELECT * FROM manifest_items WHERE request_id = ? AND result IS NOT NULL", (rid,)).fetchall():
            if i["pointer"] not in logged:
                db.audit(conn, rid, ran["actor"], "record_handled", {
                    "pointer": i["pointer"], "type": i["record_type"], "plan": i["action"], "result": i["result"],
                    "matched_on": i["matched_on"], "added_later": True, "happened_at": ran["at"]})
                logged.add(i["pointer"])
                added += 1
    conn.commit()
    return added


def choices(conn) -> dict:
    """What the filter boxes can offer."""
    every = rows(conn)
    uniq = lambda pairs: sorted(set(pairs), key=lambda p: str(p[1]).lower())  # noqa: E731
    return {"requests": sorted({r["request"] for r in every if r["request"]}, reverse=True),
            "people": uniq((r["person_key"], r["person"]) for r in every if r["person_key"]),
            "stores": uniq((r["store"], r["store_name"]) for r in every if r["store"]),
            "actions": uniq((r["action"], r["action_label"]) for r in every),
            "approvers": sorted({r["approver"] for r in every if r["approver"]})}


# a request's entries under a few short headings, each one collapsible
PHASES = {
    "Received": {"request_received", "search_terms_given", "seeds_set", "alias_added", "type_set", "type_suggested"},
    "Searched": {"discovery_ran", "jump_ran", "search_incomplete", "search_incomplete_cleared", "email_found_from_details",
                 "parent_hold_extended", "plan_shown"},
    "Approval": {"identity_verified", "erasure_approved", "approval_refused"},
    "Erased": {"vault_copies_made", "vault_copy_failed", "moved_to_vault", "record_handled", "batch_failed", "item_failed",
               "erase_ran", "erase_aborted", "ad_audiences_prepared", "manual_task_opened", "manual_task_recorded"},
    "Checked": {"verify_passed", "verify_failed", "suppression_added", "vault_check_failed"},
    "Closed": {"request_closed"},
}


def _phases(entries: list[dict]) -> list[dict]:
    """Runs of entries (oldest first) under the same heading."""
    out: list[dict] = []
    for e in entries:
        name = next((n for n, actions in PHASES.items() if e["action"] in actions), "Other")
        if not out or out[-1]["name"] != name:
            out.append({"name": name, "items": []})
        out[-1]["items"].append(e)
    for p in out:
        mine = p["items"]
        records = sum(1 for e in mine if e["action"] in ("record_handled", "moved_to_vault"))
        approved = next((e for e in mine if e["action"] == "erasure_approved"), None)
        p["at"], p["who"] = mine[-1]["at"], (approved or mine[-1])["who"]
        p["problems"] = sum(1 for e in mine if e["status"] != "ok")
        p["note"] = f"{records} records" if records else ""
    return out


def _step_rows(entries: list[dict]) -> list[dict]:
    """One line per step of a request (oldest first): when, who, why, what triggered it, how and the result. Records are
    counted, never listed one by one."""
    out = []

    def add(name, e, result="", how="", why="", bad=False):
        out.append({"name": name, "at": e["at"], "who": e["who"], "why": why or e["reason"], "trigger": e["trigger"],
                    "how": how, "result": result or e["result"], "bad": bad})

    def last(action):
        return next((e for e in reversed(entries) if e["action"] == action), None)

    if last("request_received"):
        e = last("request_received")
        add("Received", e, e["what"], e["how"])
    search = last("jump_ran")
    if search:
        found = {e["store_name"]: e["result"].replace(" found", "") for e in entries if e["action"] == "discovery_ran"}
        add("Searched", search, ", ".join(f"{k} {v}" for k, v in found.items()) + " found")
    if last("identity_verified"):
        e = last("identity_verified")
        add("Identity confirmed", e, "Confirmed", e["how"].split("; At the keyboard")[0].replace("Identity confirmed by: ", ""))
    if last("erasure_approved"):
        e = last("erasure_approved")
        add("Approved", e, e["what"], e["how"])
    ran = last("erase_ran")
    if ran:
        records = [e for e in entries if e["action"] in ("record_handled", "moved_to_vault", "item_failed")]
        why: dict = {}
        stores: dict = {}
        for e in records:
            why[e["reason"]] = why.get(e["reason"], 0) + 1
            stores[e["store_name"]] = stores.get(e["store_name"], 0) + 1
        add("Erased", ran, ran["result"], "In " + ", ".join(f"{k} ({v})" for k, v in stores.items()) if stores else "",
            "; ".join(f"{n}: {w}" for w, n in why.items()))
    checked = last("verify_passed") or last("verify_failed")
    if checked:
        add("Re-checked", checked, bad=checked["action"] == "verify_failed")
    if last("request_closed"):
        add("Closed", last("request_closed"))
    # everything not summed up above (notes, record views, holds, vault access, hand tasks, refusals) gets its own line
    summed = {"request_received", "discovery_ran", "jump_ran", "identity_verified", "erasure_approved", "erase_ran",
              "verify_passed", "verify_failed", "request_closed", "record_handled", "moved_to_vault", "vault_copies_made",
              "plan_shown", "suppression_added"}
    for e in entries:
        if e["status"] != "ok" and e["action"] != "verify_failed":
            add(e["action_label"], e, how=e["how"], why=e["reason"], bad=True)
        elif e["action"] not in summed:
            add(e["action_label"], e, how=e["how"])
    return sorted(out, key=lambda r: r["at"])


def _group(entries: list[dict]) -> list[dict]:
    """Runs of the same thing (eleven records moved to the vault) become one line that opens into the records."""
    out: list[dict] = []
    for e in entries:
        key = (e["action"], e["store"], e["status"], e["who"], e["reason"], e["trigger"], e["result"] if e["record"] else e["id"])
        if out and out[-1]["key"] == key and e["record"]:
            out[-1]["items"].append(e)
        else:
            out.append({"key": key, "items": [e], "first": e})
    for g in out:
        kinds: dict = {}
        for e in g["items"]:
            kinds[e["what"]] = kinds.get(e["what"], 0) + 1
        g["summary"] = ", ".join(f"{n} \u00d7 {k}" for k, n in kinds.items()) if len(g["items"]) > 1 else g["first"]["what"]
    return out


def _n(n: int, word: str = "record") -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def next_step(req, items, tasks) -> tuple[str, str]:
    """(what someone has to do now, the button's words), or ('', '') when nothing is waiting."""
    st = req["status"]
    if st == "closed":
        return "", ""
    if req["request_type"] == "unclear":
        return "Say whether they asked to see their data or to erase it.", "Set the type"
    if st in ("received", "verified"):
        return "The stores have not been searched.", "Search"
    if st == "discovered" and req["request_type"] == "access":
        return "Send them the report of what we hold.", "Open the request"
    if st == "discovered":
        return f"{_n(len(items))} found. Check the plan, then approve or refuse.", "Review the plan"
    if st == "approved":
        return "Approved but not erased yet.", "Run the erase"
    if tasks:
        return f"{_n(len(tasks), 'hand task')} to finish before closing.", "Finish the tasks"
    return "Erased and re-checked. It still has to be closed.", "Close the request"


def _request_facts(conn, rid: int):
    items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    tasks = conn.execute("SELECT * FROM manual_tasks WHERE request_id = ? AND status = 'open'", (rid,)).fetchall()
    return items, tasks


def todo(conn) -> list[dict]:
    """Everything waiting on a person, most urgent first: {level: 'bad'|'warn'|'info', title, text, button, url}."""
    out = []
    add = lambda rank, level, title, text, button, url: out.append(  # noqa: E731
        {"rank": rank, "level": level, "title": title, "text": text, "button": button, "url": url})
    for req in conn.execute("SELECT * FROM requests ORDER BY due_at").fetchall():
        rid, url = req["id"], f"/requests/{req['id']}"
        items, tasks = _request_facts(conn, rid)
        title = f"Request {rid} \u00b7 {person_label(req)}"
        failed = [i for i in items if i["result"] in ("failed", "vault_failed", "vault_delete_failed")]
        by_hand = [i for i in items if i["result"] == "manual_task" and i["action"] != "hold"]
        if failed:
            add(0, "bad", title, f"{_n(len(failed))} could not be erased and {'is' if len(failed) == 1 else 'are'} still "
                "in the store.", "See what failed", url)
        if by_hand:
            add(1, "warn", title, f"{_n(len(by_hand))} must be erased by hand in the other system.", "See which", url + "/report")
        if req["needs_attention"] and req["status"] != "closed":
            add(1, "warn", title, mask(req["needs_attention"], _terms(req)), "Look at it", url)
        text, button = next_step(req, items, tasks)
        if text:
            left = db.days_left(req["due_at"])
            due = f"Overdue by {_n(-left, 'day')}." if left < 0 else f"{_n(left, 'day')} left to answer."
            add(0 if left < 0 else 2, "bad" if left < 0 else "info", title, f"{text} {due}", button, url)
    due_now = holds.due_soon(conn, 0)
    if due_now:
        add(1, "warn", "Held records", f"{_n(len(due_now))} reached the delete date and "
            f"{'is' if len(due_now) == 1 else 'are'} still kept.", "Open Held", "/holds")
    later = len(holds.due_soon(conn, 30)) - len(due_now)
    if later:
        add(3, "info", "Held records", f"{_n(later)} will be deleted within 30 days. Freeze any that must be kept.",
            "Open Held", "/holds")
    waiting = conn.execute("SELECT COUNT(*) FROM vault_requests WHERE status = 'requested'").fetchone()[0]
    if waiting:
        add(1, "warn", "Locked vault", f"{_n(waiting, 'access request')} waiting for a decision.", "Decide", "/vault")
    return sorted(out, key=lambda x: x["rank"])


def stories(conn, entries: list[dict]) -> list[dict]:
    """The filtered entries as one story per request (oldest step first), newest request first."""
    reqs = {r["id"]: r for r in conn.execute("SELECT * FROM requests")}
    by: dict = {}
    for e in entries[::-1]:
        by.setdefault(e["request"], []).append(e)
    out = []
    for rid in sorted(by, key=lambda r: (r is not None, by[r][-1]["id"]), reverse=True):   # desk activity goes last
        req, mine = reqs.get(rid), by[rid]
        s = {"id": rid, "phases": _phases(mine), "steps": _step_rows(mine), "facts": [], "records": [], "row": None, "count": len(mine),
             "problems": sum(1 for e in mine if e["status"] != "ok"), "approvers": [], "outcome": [], "unlogged": []}
        if req is not None:
            items, tasks = _request_facts(conn, rid)
            results: dict = {}
            for i in items:
                if i["result"]:
                    results[i["result"]] = results.get(i["result"], 0) + 1
            s["outcome"] = [f"{n} {RESULT.get(k, k).lower()}" for k, n in results.items()]
            s["person"], s["type"] = full_person(req), req["request_type"]
            s["next"], s["button"] = next_step(req, items, tasks)
            s["names"] = []   # who did the steps a person decides, straight from the log
            for label, action in (("Opened by", "request_received"), ("Identity checked by", "identity_verified"),
                                  ("Approved by", "erasure_approved"), ("Closed by", "request_closed")):
                hit = conn.execute("SELECT actor FROM audit_events WHERE request_id = ? AND action = ? ORDER BY id DESC LIMIT 1",
                                   (rid, action)).fetchone()
                if hit:
                    s["names"].append((label, _actor(hit[0])))
            s["state"] = "Closed" if req["status"] == "closed" else "Open"
            s["stages"] = timeline(conn, rid)["stages"]
            every = rows(conn, request=rid)   # the facts at the top do not change with the filters
            steps = {x["name"]: x for x in _step_rows(every[::-1])}
            received = steps.get("Received", {})
            signed = lambda n: (f"{steps[n]['who']}", steps[n]["at"]) if n in steps else ("Not yet", "")  # noqa: E731
            s["facts"] = [
                ("Person", full_person(req), ""), ("Request", f"{req['request_type'].capitalize()}, {s['state'].lower()}", ""),
                ("Reason", received.get("why", "Not recorded"), ""), ("Triggered by", received.get("trigger") or "Not recorded", ""),
                ("Received", received.get("who", "Not recorded"), received.get("at", "")),
                ("Identity confirmed by", *signed("Identity confirmed")), ("Approved by", *signed("Approved")),
                ("Closed by", *signed("Closed")), ("Answer by", req["due_at"][:10], ""),
                ("Result", ", ".join(s["outcome"]) or "Nothing erased yet", "")]
            # the columns of the request's row, and every piece of data acted on, with who and when
            done = ", ".join(s["outcome"])
            asked = "Erase" if req["request_type"] == "erasure" else "Show their data"
            approved = steps.get("Approved")
            s["row"] = {"email": req["email"] or s["person"], "action": asked, "done": done or s["next"],
                        "raised_by": received.get("who", "no name recorded"), "date": received.get("at") or req["received_at"],
                        "approved_by": approved["who"] if approved else "", "approved_at": approved["at"] if approved else ""}
            contains = {kind: ", ".join(holds_) for kind, holds_ in wording.KINDS.values()}
            s["records"] = [{**e, "contains": contains.get(e["what"], "other details")} for e in every[::-1]
                            if e["record"] and e["action"] in ("record_handled", "moved_to_vault", "item_failed",
                                                               "vault_copy_failed", "hold_expired_deleted")]
            # requests erased before each record got its own line: show what the request itself records, and say so
            logged = {r[0] for r in conn.execute(
                "SELECT json_extract(detail, '$.pointer') FROM audit_events WHERE request_id = ? AND action IN "
                "('record_handled', 'moved_to_vault')", (rid,))}
            terms = _terms(req)
            for i in items:
                if i["result"] and i["pointer"] not in logged:
                    store, what, ref = _record(i["pointer"], i["record_type"], terms)
                    s["unlogged"].append({"what": what, "record": ref, "store_name": STORES.get(store, store),
                                          "result": RESULT.get(i["result"], i["result"])})
        out.append(s)
    return out


def timeline(conn, rid: int) -> dict:
    entries = rows(conn, request=rid)[::-1]
    stages = []
    for label, actions in STAGES:
        hit = next((r for r in reversed(entries) if r["action"] in actions), None)
        stages.append({"label": label, "entry": hit})
    last_done = max((i for i, s in enumerate(stages) if s["entry"]), default=-1)
    for i, s in enumerate(stages):   # a later step happened, so this one was not missed: it was just not written down
        s["missing"] = "" if s["entry"] else ("not recorded" if i < last_done else "not yet")
    req = db.get_request(conn, rid)
    step = next_step(req, *_request_facts(conn, rid))[0] if req is not None else ""
    return {"next": step, "stages": stages, "entries": entries, "problems": [r for r in entries if r["status"] != "ok"]}


COLUMNS = [("entry", "id"), ("time_utc", "at"), ("request", "request"), ("person", "person"), ("action", "action_label"),
           ("done_by", "who"), ("approver", "approver"), ("what", "what"), ("record_id", "record"), ("store", "store_name"),
           ("how", "how"), ("result", "result"),
           ("reason", "reason"), ("triggered_by", "trigger"), ("added_to_log_later", "written")]


def to_csv(conn, entries: list[dict]) -> str:
    def safe(v):   # a spreadsheet must not run anything as a formula
        v = "" if v is None else str(v)
        return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v

    hashes = dict(conn.execute("SELECT event_id, hash FROM audit_chain").fetchall())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c for c, _ in COLUMNS] + ["chain_hash"])
    for r in entries:
        w.writerow([safe(r[k]) for _, k in COLUMNS] + [hashes.get(r["id"], "")])
    return buf.getvalue()
