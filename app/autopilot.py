"""Autopilot: mail in -> request -> verify -> search -> approve -> erase -> re-check -> close.

Runs every step the dashboard buttons run, with the same checks and the same audit log.
It stops and holds the request for a person (hold_reason on the request) when:
- the sender is not authenticated (DKIM/SPF fail or missing): possible spoof
- the email does not clearly ask for erasure or access
- the person already has an open request (the new email is logged on that one)
- erase cannot finish, e.g. a real store with erase switched off, or records still found afterwards

Approval: the two-person rule is met by a written policy instead of a second person
(approver "policy:auto-erasure"), only when the sender passed DKIM/SPF. Turn it off with
ERASURE_DESK_AUTO_APPROVE=0 and erasures will wait at "discovered" for a human approver.
"""

from __future__ import annotations

import logging
import os
import threading
import time

from app import assist, db, erasure, mailbox
from app.discovery import run_discovery
from app.intake import parse_dpo_email

ACTOR = "autopilot"
POLICY_APPROVER = "policy:auto-erasure"
log = logging.getLogger("erasure_desk.autopilot")
_lock = threading.Lock()
status = {"last_checked": None, "last_error": None, "processed": 0}


def auto_approve_on() -> bool:
    return os.environ.get("ERASURE_DESK_AUTO_APPROVE", "1") != "0"


def hold(conn, rid: int, reason: str) -> None:
    conn.execute("UPDATE requests SET hold_reason = ? WHERE id = ?", (reason, rid))
    db.audit(conn, rid, ACTOR, "held_for_review", {"reason": reason})
    conn.commit()


def _open_request_for(conn, email: str):
    return conn.execute("SELECT id FROM requests WHERE email = ? AND status != 'closed' ORDER BY id LIMIT 1",
                        (email,)).fetchone()


def handle_email(conn, raw: str) -> tuple:
    """Turns one email into a request and drives it as far as policy allows. Returns (outcome, request_id)."""
    parsed = parse_dpo_email(raw)
    if "@" not in parsed["email"]:
        return "ignored: no sender address", None
    kind = parsed["request_type"]
    suggestion = assist.classify_email(raw)  # None unless Claude assist is switched on
    if kind == "unclear" and suggestion and suggestion.get("request_type") in ("erasure", "access"):
        kind = suggestion["request_type"]

    existing = _open_request_for(conn, parsed["email"])
    if existing:
        db.audit(conn, existing["id"], ACTOR, "follow_up_email_received",
                 {"subject": parsed["subject"][:120], "type_guess": kind})
        conn.commit()
        return "linked to open request", existing["id"]

    rid = db.create_request(conn, parsed["email"], parsed["phone"], "dpo_mailbox", kind, ACTOR,
                            subject=parsed["subject"])
    if suggestion:
        db.audit(conn, rid, "claude-assist", "type_suggested", suggestion)
        conn.commit()
    run(conn, rid, raw)
    return "request created", rid


def run(conn, rid: int, raw: str) -> None:
    """Drives one request forward. Each step reuses the same function the dashboard uses."""
    req = db.get_request(conn, rid)
    if req["request_type"] not in ("erasure", "access"):
        return hold(conn, rid, "email does not clearly ask for erasure or access; set the type")

    ok, how = mailbox.sender_authenticated(raw)
    if not ok:
        return hold(conn, rid, f"identity not verified: {how}")
    try:
        erasure.verify_identity(conn, rid, ACTOR, f"email received from the address on record; {how}")
        n = run_discovery(conn, rid, ACTOR)
        if req["request_type"] == "access":
            erasure.close(conn, rid, ACTOR)
            return
        if n == 0:
            db.audit(conn, rid, ACTOR, "nothing_held", {"note": "no records found in any connected store"})
            # Still add the suppression entry so they are not imported later.
            db.set_status(conn, rid, "approved")
            db.audit(conn, rid, POLICY_APPROVER, "erasure_approved", {"items": 0})
            conn.commit()
            erasure.erase(conn, rid, ACTOR)
            erasure.close(conn, rid, ACTOR)
            return
        if not auto_approve_on():
            return hold(conn, rid, "waiting for a human approver (auto-approve is off)")
        erasure.approve(conn, rid, POLICY_APPROVER, ACTOR)
        erasure.erase(conn, rid, ACTOR)
        erasure.close(conn, rid, ACTOR)
    except erasure.StepError as e:
        hold(conn, rid, str(e))


def check_inbox() -> dict:
    """Reads the mailbox once and handles every new email. Safe to call from the button and the timer."""
    counts = {"new": 0, "requests": 0, "ignored": 0}
    with _lock, db.connect() as conn:
        try:
            for name, raw in mailbox.fetch_messages():
                key = mailbox.message_key(name, raw)
                if mailbox.already_seen(conn, key):
                    continue
                counts["new"] += 1
                if parse_dpo_email(raw)["request_type"] == "unclear" and not _looks_like_request(raw):
                    mailbox.mark_seen(conn, key, "ignored: not a data request")
                    counts["ignored"] += 1
                else:
                    outcome, rid = handle_email(conn, raw)
                    mailbox.mark_seen(conn, key, outcome, rid)
                    counts["requests"] += 1
                conn.commit()
            status["last_error"] = None
        except Exception as e:  # keep the timer alive; show the error on the home page
            log.exception("inbox check failed")
            status["last_error"] = f"{type(e).__name__}: {e}"
        status["last_checked"] = db.now()
        status["processed"] += counts["new"]
    return counts


def _looks_like_request(raw: str) -> bool:
    """Unclear emails still become a request (held for a person) if they mention personal data at all."""
    text = raw.lower()
    return any(w in text for w in ("my data", "personal data", "my information", "dpdp", "privacy", "my details"))


def start_background(interval: int) -> None:
    def loop():
        while True:
            check_inbox()
            time.sleep(interval)
    threading.Thread(target=loop, name="inbox-poller", daemon=True).start()
