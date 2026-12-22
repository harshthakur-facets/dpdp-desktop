"""The per-request report: what was found, what was deleted, what is held and until when, what was redacted, what a
person still has to do by hand. Pointers and counts only: it never contains a record's values."""

from __future__ import annotations

from datetime import date

from app import audit_view, db

MANUAL_HELP = ("A person must do this one by hand in that system (no automatic connector, or the store is read-only here). "
               "Record when it was done.")


def _chain_text(hops) -> str:
    import json
    try:
        return " → ".join(h["text"] for h in json.loads(hops)) if hops else ""
    except ValueError:
        return ""


def build(conn, rid: int, today: date | None = None) -> dict:
    today = today or date.today()
    req = db.get_request(conn, rid)
    if req is None:
        raise ValueError(f"no request {rid}")
    items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ? ORDER BY store, record_type, pointer", (rid,)).fetchall()
    holds = {h["pointer"]: h for h in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,))}

    def row(i):
        h = holds.get(i["pointer"])
        return {"store": i["store"], "type": i["record_type"], "pointer": i["pointer"], "class": i["retention_class"],
                "matched_on": i["matched_on"], "confidence": i["confidence"], "summary": i["summary"],
                "plan": i["action"], "result": i["result"], "record_date": (i["record_date"] or "")[:10],
                "hold_until": (h["hold_until"] if h else i["hold_until"]), "basis": h["basis"] if h else None,
                "hold_status": h["status"] if h else None, "score": i["score"], "note": i["note"], "chain": _chain_text(i["hops"]), "deleted_at": (h["deleted_at"] or "")[:10] if h and h["deleted_at"] else None}

    rows = [row(i) for i in items]
    sections = {
        "held": [r for r in rows if r["result"] == "held" and r["hold_status"] != "deleted"],
        "deleted": [r for r in rows if r["result"] == "deleted" or r["hold_status"] == "deleted"],
        "redacted": [r for r in rows if r["result"] == "redacted"],
        "manual": [r for r in rows if r["result"] == "manual_task"],
        "not_ticked": [r for r in rows if r["result"] == "skipped_by_reviewer"],
        "already_gone": [r for r in rows if r["result"] == "already_gone"],
        "failed": [r for r in rows if r["result"] == "failed"],
        "planned": [r for r in rows if not r["result"]],
    }
    for r in sections["held"]:
        r["days_left"] = (date.fromisoformat(r["hold_until"]) - today).days if r["hold_until"] else None
    from app import ad_audiences
    tasks = [{k: t[k] for k in ("title", "in_source", "status", "done_by", "done_at", "note")} for t in ad_audiences.tasks(conn, rid)]
    import json as _json
    ev = conn.execute("SELECT detail FROM audit_events WHERE request_id = ? AND action = 'jump_ran' ORDER BY id DESC LIMIT 1",
                      (rid,)).fetchone()
    try:
        search_notes = list(_json.loads(ev["detail"]).get("notes", [])) if ev and ev["detail"] else []
    except ValueError:
        search_notes = []
    suppression = conn.execute("SELECT COUNT(*) FROM suppression WHERE request_id = ?", (rid,)).fetchone()[0]
    return {
        "request": {"id": req["id"], "email": req["email"], "type": req["request_type"], "channel": req["channel"],
                    "status": req["status"], "received": req["received_at"][:10], "respond_by": req["due_at"][:10],
                    "approved_by": req["approved_by"], "other_addresses": len(db.identifiers(req)) - 1,
                    "open_point": req["needs_attention"]},
        "found": len(rows), "counts": {k: len(v) for k, v in sections.items()}, "sections": sections,
        "suppression_entries": suppression, "tasks": tasks, "search_notes": search_notes,
        "audit": audit_view.rows(conn, request=rid)[::-1],   # plain words, personal data masked
        "as_of": today.isoformat(),
    }


def _table(rows, cols):
    head = "| " + " | ".join(c[0] for c in cols) + " |\n|" + "---|" * len(cols) + "\n"
    return head + "\n".join("| " + " | ".join(str(c[1](r) if c[1](r) is not None else "") for c in cols) + " |" for r in rows) + "\n"


def to_markdown(rep: dict) -> str:
    q, s, c = rep["request"], rep["sections"], rep["counts"]
    out = [f"# Data request #{q['id']}: record of action", "",
           f"Person: {q['email']} ({q['other_addresses']} other confirmed address(es)) · type: {q['type']} · via {q['channel']}  ",
           f"Received {q['received']} · respond by {q['respond_by']} · status **{q['status']}** · approved by {q['approved_by'] or 'nobody yet'} · report as of {rep['as_of']}", ""]
    if q["open_point"] and q["status"] != "closed":
        out += [f"**Open point:** {q['open_point']}", ""]
    access = q["type"] == "access"
    if access:
        out += [f"Found **{rep['found']}** records about this person, all to be **shown to them** in this report. Nothing is "
                "held, changed or deleted by an access request.", ""]
    else:
        out += [f"Found **{rep['found']}** records: {c['held']} held, {c['deleted']} deleted, {c['redacted']} redacted, "
                f"{c['manual']} for a person to do by hand, {c['not_ticked']} left alone by the reviewer, {c['planned']} not acted on yet"
                + (f", **{c['failed']} failed**" if c["failed"] else "") + f". Hashed suppression entries added: {rep['suppression_entries']}.", ""]
    base = [("Store", lambda r: r["store"]), ("Record", lambda r: f"{r['type']} `{r['pointer']}`")]
    if s["held"]:
        out += ["## Held (restricted, out of active use)", "",
                "Kept because the law says so. A timer deletes each one on its date; nobody can open it except through the locked vault.", "",
                _table(s["held"], base + [("Class", lambda r: r["class"]), ("Record date", lambda r: r["record_date"]),
                                          ("Delete on", lambda r: r["hold_until"]), ("Days left", lambda r: r["days_left"]),
                                          ("Why kept", lambda r: r["basis"])])]
    if s["deleted"]:
        out += ["## Deleted", "", _table(s["deleted"], base + [("Class", lambda r: r["class"]), ("Deleted on", lambda r: r["deleted_at"] or "at erase")])]
    if s["redacted"]:
        out += ["## Redacted (the person's email and phone were removed from a shared record; the record itself stays)", "",
                _table(s["redacted"], base + [("Check by hand", lambda r: r["note"])])]
    if s["manual"]:
        out += ["## Left for a person to do by hand", "", MANUAL_HELP, "", _table(s["manual"], base + [("Plan", lambda r: r["plan"])])]
    if rep.get("tasks"):
        out += ["## Ad platforms (tracked manual tasks)", "",
                "HubSpot source lists first, then each platform by hand. Google website remarketing lists cannot remove one "
                "person; membership ends when the list duration runs out.", "",
                _table(rep["tasks"], [("Task", lambda t: t["title"]), ("On a source list", lambda t: t["in_source"]),
                                      ("Status", lambda t: t["status"]), ("By", lambda t: t["done_by"]),
                                      ("On", lambda t: (t["done_at"] or "")[:10]), ("Note", lambda t: t["note"])])]
    if s["not_ticked"]:
        out += ["## Found but not touched (not ticked by the reviewer)", "",
                "Usually uncertain matches (a shared phone number, a +tag address). Nothing was changed.", "",
                _table(s["not_ticked"], base + [("Matched on", lambda r: r["matched_on"]), ("Confidence", lambda r: r["confidence"]),
                                                ("Score", lambda r: r["score"]), ("How it was reached", lambda r: r["chain"])])]
    if s["failed"]:
        out += ["## FAILED: needs attention", "", _table(s["failed"], base)]
    if s["planned"] and access:
        out += ["## What the person is shown", "",
                _table(s["planned"], base + [("Class", lambda r: r["class"]), ("Record date", lambda r: r["record_date"]),
                                             ("Matched on", lambda r: r["matched_on"]), ("Confidence", lambda r: r["confidence"]),
                                             ("How it was reached", lambda r: r["chain"])])]
    elif s["planned"]:
        out += ["## Planned, not acted on yet", "", _table(s["planned"], base + [("Plan", lambda r: r["plan"]), ("Class", lambda r: r["class"]),
                                          ("Would be held until", lambda r: r["hold_until"]), ("Matched on", lambda r: r["matched_on"]),
                                          ("Score", lambda r: r["score"]), ("How it was reached", lambda r: r["chain"])])]
    if rep.get("search_notes"):
        out += ["## What the search could not see", ""] + [f"- {n}" for n in rep["search_notes"]] + [""]
    out += ["## Steps taken (audit log)", "", _table(rep["audit"], [
        ("When (UTC)", lambda e: e["at"]), ("Who", lambda e: e["who"]), ("Action", lambda e: e["action_label"]),
        ("What", lambda e: f"{e['what']} {e['record']}".strip()), ("Where", lambda e: e["store_name"]),
        ("How", lambda e: e["how"]), ("Result", lambda e: e["result"]),
        ("Why", lambda e: e["reason"]), ("Triggered by", lambda e: e["trigger"])]), ""]
    out += ["Backups are not edited; they expire on their normal schedule, and any restore must replay erasures first. "
            "Technical record, not legal advice.", ""]
    return "\n".join(out)
