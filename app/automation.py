"""The automatic path from a DPO email to a closed request.

For each new email:
  ignore auto-replies -> create request -> check the sender was authenticated by the mail server ->
  verify -> search every store -> classify by retention rules -> prepare the plan -> WAIT for a human to approve.
After approval (done on the request page): erase, hold, re-check, suppress, close.

Anything unclear is NOT guessed at. The request is flagged "needs attention" with the reason, and the
home page shows a queue. Nothing is ever emailed from here: the tool only reads.

Deleting is never automatic. For a clear, authenticated erasure request the tool does everything up to the
final step (identify, search, sort by retention rules, plan holds), then waits for a named human to approve.
Only that approval, with the person's email and the record count typed in, lets erase run.
"""

from __future__ import annotations


from app import db, erasure
from app.connectors import ALL_CONNECTORS
from app.discovery import run_discovery
from app.intake import inspect_email

BOT = "mailbox-bot"


def process_email(conn, raw: str, connectors=None) -> dict:
    """Handles one raw email. Returns {'outcome': ..., 'request_id': ...}. Safe to call twice on the same email."""
    connectors = connectors if connectors is not None else ALL_CONNECTORS
    info = inspect_email(raw)

    def done(outcome, rid=None):
        conn.execute("INSERT INTO inbox_seen (message_id, request_id, at, outcome) VALUES (?,?,?,?)",
                     (info["message_id"], rid, db.now(), outcome))
        conn.commit()
        return {"outcome": outcome, "request_id": rid}

    if conn.execute("SELECT 1 FROM inbox_seen WHERE message_id = ?", (info["message_id"],)).fetchone():
        return {"outcome": "duplicate", "request_id": None}
    if info["is_auto"] or "@" not in info["email"]:
        return done("ignored_auto_or_no_sender")

    rid = db.create_request(conn, info["email"], info["phone"], "dpo_email", info["request_type"], BOT,
                            subject=info["subject"])

    # 1. Reasons a person must decide. Collected, never guessed past.
    problems = []
    if info["request_type"] not in ("erasure", "access"):
        problems.append("the email does not clearly ask to delete or to see data")
    if not info["authenticated"]:
        problems.append("the mail server did not authenticate the sender (could be spoofed)")
    if info["reply_to_differs"]:
        problems.append("Reply-To is a different address from the sender")
    if info["third_party"]:
        problems.append("looks like a request on behalf of someone else; proof of authority needed")
    if info["other_emails"]:
        problems.append(f"lists {len(info['other_emails'])} other email address(es); control of them is not proven")
    if problems:
        db.flag(conn, rid, "; ".join(problems))
        conn.commit()
        return done("needs_attention", rid)

    # 2. Verified automatically: the receiving server vouches that the email really came from this address.
    erasure.verify_identity(conn, rid, BOT, "automatic: sender authenticated by the mail server "
                                            "(DMARC, or DKIM and SPF pass); request came from the address itself")
    db.set_seeds(conn, rid, info["names"], info["addresses"], BOT)
    found = run_discovery(conn, rid, BOT, connectors)
    if found == 0 and not info["names"] and len(info["display_name"].split()) >= 2:
        # Nothing under the email. Last resort: try the name on the From line (weak: every match is only 'possible').
        db.set_seeds(conn, rid, [info["display_name"]], info["addresses"], BOT)
        found = run_discovery(conn, rid, BOT, connectors)

    if found == 0:
        db.flag(conn, rid, "nothing found under the sender's address; the person may hold data under another "
                           "address (check by hand), or we hold nothing")
        conn.commit()
        return done("needs_attention", rid)
    if info["request_type"] == "access":
        db.flag(conn, rid, "access request: the list of what we hold is ready on the report page")
        conn.commit()
        return done("needs_attention", rid)

    # 3. Erasure: everything is prepared, then it STOPS. Only a named human can give the final approval.
    summ = erasure.plan_summary(conn, rid)
    db.flag(conn, rid, f"ready for your approval: {summ['delete']} to delete, {summ['redact']} to remove from shared "
                       f"records, {summ['hold']} to hold for a legal period"
                       + (f", {summ['low_confidence']} uncertain match(es) need your decision" if summ["low_confidence"] else ""))
    conn.commit()
    return done("awaiting_approval", rid)


def resolve(conn, rid: int, actor: str, note: str = "") -> None:
    """A person has dealt with a flagged request."""
    conn.execute("UPDATE requests SET needs_attention = NULL WHERE id = ?", (rid,))
    db.audit(conn, rid, actor, "attention_cleared", {"note": note[:200]} if note else None)
    conn.commit()
