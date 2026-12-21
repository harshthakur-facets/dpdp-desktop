"""After a backup is restored, erased people can reappear. This finds them again.

The suppression list holds only hashes of the emails of people already erased. After a restore, run replay(): it scans
every record in every store, hashes each email on it, and for each match opens a NEW erasure request that goes through the
normal flow (search, plan, human approval). It never deletes anything by itself.

Limits: it matches emails only (not phones or names); and a person who legitimately signed up again after their erasure
will also be matched, which is why a person must approve each request.
"""

from __future__ import annotations

from app import db, erasure
from app.connectors import ALL_CONNECTORS
from app.connectors.base import fingerprint
from app.discovery import run_discovery
from app.matching import normalise

BOT = "restore-replay"


def find_restored(conn, connectors=None) -> dict:
    """{email: first request id that erased it} for every erased address now present on an active (unrestricted) record."""
    connectors = connectors if connectors is not None else ALL_CONNECTORS
    erased = {r["value_hash"]: r["request_id"] for r in conn.execute("SELECT value_hash, request_id FROM suppression WHERE kind = 'email'")}
    hits: dict = {}
    for c in connectors:
        for r in c.iter_records():
            if r.held:
                continue
            for e in list(r.emails) + list(r.text_emails):
                if e and "@" in e and fingerprint(normalise(e)) in erased:
                    hits.setdefault(normalise(e), erased[fingerprint(normalise(e))])
    return hits


def replay(conn, connectors=None) -> dict:
    connectors = connectors if connectors is not None else ALL_CONNECTORS
    hits = find_restored(conn, connectors)
    made = []
    for email, old_rid in sorted(hits.items()):
        open_ = conn.execute("SELECT id FROM requests WHERE email = ? AND channel = 'restore_replay' AND status NOT IN ('closed','erased')",
                             (email,)).fetchone()
        if open_:
            continue   # already waiting for a person
        rid = db.create_request(conn, email, None, "restore_replay", "erasure", BOT, subject=f"restored after request #{old_rid}")
        erasure.verify_identity(conn, rid, BOT, f"restore replay: this address was already erased and suppressed (request #{old_rid})")
        run_discovery(conn, rid, BOT, connectors)
        db.flag(conn, rid, f"found again after a backup restore (erased in request #{old_rid}); review and approve, "
                           "or clear it if the person legitimately signed up again")
        made.append(rid)
    db.audit(conn, None, BOT, "restore_replay_ran", {"people_found": len(hits), "requests_opened": len(made)})
    conn.commit()
    return {"people_found": len(hits), "requests": made}


if __name__ == "__main__":
    with db.connect() as c:
        print(replay(c))
