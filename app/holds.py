"""Records held for a legal period: the timer that deletes them when the period ends, and extensions.

A held record is either in the desk's encrypted vault (kept_in = 'vault': erase() copied it there and removed it from its
store) or, where a store cannot give it up, locked down in place. run_due() is the clock: when hold_until passes, the
vault copy is destroyed (or the in-place record deleted) and that is audited. Frozen holds are never touched.
extend() is how counsel puts a longer hold on a record (dispute, investigation); it is audited with a reason.
"""

from __future__ import annotations

from datetime import date

from app import db
from app.connectors import ALL_CONNECTORS


def run_due(conn, connectors=None, today: date | None = None) -> dict:
    connectors = {c.name: c for c in (connectors if connectors is not None else ALL_CONNECTORS)}
    today = (today or date.today()).isoformat()
    counts = {"deleted": 0, "manual": 0, "frozen": 0}
    due = conn.execute("SELECT * FROM holds WHERE status = 'held' AND hold_until <= ?", (today,)).fetchall()
    for h in due:
        if h["frozen_reason"]:   # a dispute or investigation: the timer must not delete it
            counts["frozen"] += 1
            continue
        if h["kept_in"] == "vault":   # the record left its store when it was held: its date ends the vault copy
            from app import vault
            if h["vault_copy_id"]:
                vault.destroy(conn, h["vault_copy_id"])
            conn.execute("UPDATE holds SET status = 'deleted', deleted_at = ? WHERE id = ?", (db.now(), h["id"]))
            db.audit(conn, h["request_id"], "hold-timer", "hold_expired_deleted",
                     {"pointer": h["pointer"], "class": h["retention_class"], "result": "vault copy destroyed"})
            counts["deleted"] += 1
            continue
        c = connectors.get(h["store"])
        if c is None or not c.can_erase:
            db.audit(conn, h["request_id"], "hold-timer", "hold_due_manual", {"pointer": h["pointer"]})
            counts["manual"] += 1
            continue
        result = c.erase(h["pointer"], "delete", "", None)
        conn.execute("UPDATE holds SET status = 'deleted', deleted_at = ? WHERE id = ?", (db.now(), h["id"]))
        db.audit(conn, h["request_id"], "hold-timer", "hold_expired_deleted",
                 {"pointer": h["pointer"], "class": h["retention_class"], "result": result})
        counts["deleted"] += 1
    conn.commit()
    return counts


def extend(conn, hold_id: int, until: str, reason: str, actor: str) -> None:
    h = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
    if h is None or h["status"] != "held":
        raise ValueError("no such active hold")
    if until <= h["hold_until"]:
        raise ValueError("a hold can only be extended, not shortened")
    if not reason.strip():
        raise ValueError("give a reason (for example: dispute, investigation)")
    conn.execute("UPDATE holds SET hold_until = ? WHERE id = ?", (until, hold_id))
    db.audit(conn, h["request_id"], actor, "hold_extended", {"pointer": h["pointer"], "from": h["hold_until"],
                                                            "to": until, "reason": reason[:200]})
    conn.commit()


def freeze(conn, hold_id: int, reason: str, actor: str) -> None:
    """Stops the timer deleting this record (dispute, investigation, regulator request). Anyone named may freeze;
    only a higher authority may release it (see unfreeze). Freezing is always the safe direction."""
    h = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
    if h is None or h["status"] != "held":
        raise ValueError("no such active hold")
    if len(reason.strip()) < 10:
        raise ValueError("give a reason (at least 10 characters)")
    conn.execute("UPDATE holds SET frozen_reason = ? WHERE id = ?", (reason.strip()[:300], hold_id))
    db.audit(conn, h["request_id"], actor, "hold_frozen", {"pointer": h["pointer"], "reason": reason.strip()[:200]})
    conn.commit()


def unfreeze(conn, hold_id: int, approver: str, note: str) -> None:
    import os
    allowed = {a.strip().lower() for a in os.environ.get("ERASURE_DESK_VAULT_APPROVERS", "").split(",") if a.strip()}
    if approver.strip().lower() not in allowed:
        raise ValueError("only a vault approver (ERASURE_DESK_VAULT_APPROVERS) may release a frozen hold")
    h = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
    if h is None or not h["frozen_reason"]:
        raise ValueError("that hold is not frozen")
    conn.execute("UPDATE holds SET frozen_reason = NULL WHERE id = ?", (hold_id,))
    db.audit(conn, h["request_id"], approver, "hold_unfrozen", {"pointer": h["pointer"], "note": note.strip()[:200]})
    conn.commit()


def due_soon(conn, days: int = 30, today: date | None = None) -> list:
    """Holds that the timer will delete within `days`. Shown on the holds page so counsel can freeze or extend in time."""
    from datetime import timedelta
    t = today or date.today()
    return conn.execute("SELECT * FROM holds WHERE status = 'held' AND frozen_reason IS NULL AND hold_until <= ? ORDER BY hold_until",
                        ((t + timedelta(days=days)).isoformat(),)).fetchall()
