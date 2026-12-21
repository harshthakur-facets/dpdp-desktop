"""The locked vault: records held under legal retention stay sealed.

Normal screens and searches never show a held record (discovery skips them, the holds page lists only a pointer).
To look at one, a person files a request that names who asks, the legal basis (which authority or law) and the
minimum scope (which fields). A DIFFERENT, higher-authority person approves or denies. If approved, the read is
time-limited, shows only the granted fields, and every request, decision and read goes to the audit log.

Roles (environment variables, comma-separated emails or names):
  ERASURE_DESK_VAULT_APPROVERS  higher authority who may release. Empty means NOBODY can release (fails closed).
  ERASURE_DESK_APPROVERS        the DPO(s) who approve deletions. They may NOT approve vault releases:
                                the two roles stay separate.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from app import db

MAX_HOURS = 72
DEFAULT_HOURS = 24
MAX_FIELDS = 10
RESERVED = {"mailbox-bot", "auto-policy", "operator", "local-operator", "claude-assist", "automation"}


class VaultError(Exception):
    pass


def _roles(var: str) -> set[str]:
    return {a.strip().lower() for a in os.environ.get(var, "").split(",") if a.strip()}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def _parse_scope(scope: str) -> list[str]:
    s = [f.strip() for f in (scope or "").replace(";", ",").split(",") if f.strip()]
    if not s:
        raise VaultError("name the minimum scope: 'existence' or the exact fields needed")
    if s == ["existence"]:
        return s
    if "existence" in s:
        raise VaultError("'existence' stands alone; it cannot be mixed with fields")
    if len(s) > MAX_FIELDS or "*" in s or "all" in [x.lower() for x in s]:
        raise VaultError(f"ask for specific fields only (at most {MAX_FIELDS}); no 'all'")
    return s


def request_access(conn, hold_id: int, requester: str, legal_basis: str, scope: str, hours: int = DEFAULT_HOURS) -> int:
    requester = (requester or "").strip()
    if not requester or requester.lower() in RESERVED:
        raise VaultError("a named person must make the request")
    if len((legal_basis or "").strip()) < 10:
        raise VaultError("state the legal basis: which authority or law, and a reference (at least a short sentence)")
    fields = _parse_scope(scope)
    if not 1 <= int(hours) <= MAX_HOURS:
        raise VaultError(f"access can last 1 to {MAX_HOURS} hours")
    hold = conn.execute("SELECT * FROM holds WHERE id = ?", (hold_id,)).fetchone()
    if hold is None or hold["status"] != "held":
        raise VaultError("no such held record (it may already be deleted)")
    cur = conn.execute(
        "INSERT INTO vault_requests (hold_id, requester, legal_basis, scope, status, created_at, requested_hours) "
        "VALUES (?,?,?,?, 'requested', ?, ?)",
        (hold_id, requester, legal_basis.strip(), ",".join(fields), db.now(), int(hours)))
    vid = cur.lastrowid
    db.audit(conn, hold["request_id"], requester, "vault_access_requested",
             {"vault_request": vid, "pointer": hold["pointer"], "basis": legal_basis.strip()[:200],
              "scope": ",".join(fields), "hours": int(hours)})
    conn.commit()
    return vid


def decide(conn, vid: int, approver: str, approve: bool, note: str = "", narrow_to: str | None = None) -> None:
    approver_n = (approver or "").strip().lower()
    v = conn.execute("SELECT * FROM vault_requests WHERE id = ?", (vid,)).fetchone()
    if v is None or v["status"] != "requested":
        raise VaultError("this request is not waiting for a decision")
    hold = conn.execute("SELECT * FROM holds WHERE id = ?", (v["hold_id"],)).fetchone()
    allowed = _roles("ERASURE_DESK_VAULT_APPROVERS")
    if not approver_n or approver_n in RESERVED:
        raise VaultError("a named person must decide")
    if not allowed:
        raise VaultError("no vault approvers are set (ERASURE_DESK_VAULT_APPROVERS): nothing can be released")
    if approver_n not in allowed:
        raise VaultError("this person is not a vault approver")
    if approver_n in _roles("ERASURE_DESK_APPROVERS"):
        raise VaultError("the DPO who approves deletions cannot also release vault records (separate roles)")
    if approver_n == v["requester"].strip().lower():
        raise VaultError("nobody can approve their own request")
    req = conn.execute("SELECT approved_by FROM requests WHERE id = ?", (hold["request_id"],)).fetchone()
    if req and req["approved_by"] and req["approved_by"].strip().lower() == approver_n:
        raise VaultError("the person who approved this record's erasure cannot release it")
    if not approve:
        if not note.strip():
            raise VaultError("give a reason for denying")
        conn.execute("UPDATE vault_requests SET status='denied', approver=?, decided_at=?, decision_note=? WHERE id=?",
                     (approver, db.now(), note.strip()[:300], vid))
        db.audit(conn, hold["request_id"], approver, "vault_access_denied", {"vault_request": vid, "reason": note.strip()[:200]})
        conn.commit()
        return
    asked = _parse_scope(v["scope"])
    granted = asked
    if narrow_to and narrow_to.strip():
        granted = _parse_scope(narrow_to)
        if granted != ["existence"] and not (asked != ["existence"] and set(granted) <= set(asked)):
            raise VaultError("an approver can only narrow the scope, never widen it")
    expires = _iso(_now() + timedelta(hours=v["requested_hours"]))
    conn.execute("UPDATE vault_requests SET status='approved', approver=?, decided_at=?, granted_scope=?, expires_at=?, "
                 "decision_note=? WHERE id=?", (approver, db.now(), ",".join(granted), expires, note.strip()[:300], vid))
    db.audit(conn, hold["request_id"], approver, "vault_access_approved",
             {"vault_request": vid, "granted": ",".join(granted), "expires_at": expires})
    conn.commit()


def expire_due(conn) -> int:
    rows = conn.execute("SELECT * FROM vault_requests WHERE status = 'approved' AND expires_at <= ?", (_iso(_now()),)).fetchall()
    for v in rows:
        hold = conn.execute("SELECT request_id FROM holds WHERE id = ?", (v["hold_id"],)).fetchone()
        conn.execute("UPDATE vault_requests SET status = 'expired' WHERE id = ?", (v["id"],))
        if hold:
            db.audit(conn, hold["request_id"], "vault-timer", "vault_access_expired", {"vault_request": v["id"]})
    conn.commit()
    return len(rows)


def read(conn, vid: int, reader: str, connectors: dict) -> dict:
    """One time-limited, minimum-scope read. Only the person who asked, and only while the approval lasts."""
    expire_due(conn)
    v = conn.execute("SELECT * FROM vault_requests WHERE id = ?", (vid,)).fetchone()
    if v is None or v["status"] != "approved":
        raise VaultError("there is no active approval for this request")
    if (reader or "").strip().lower() != v["requester"].strip().lower():
        raise VaultError("only the person who made the request can read the record")
    hold = conn.execute("SELECT * FROM holds WHERE id = ?", (v["hold_id"],)).fetchone()
    if hold is None or hold["status"] != "held":
        raise VaultError("the record has been deleted since the approval")
    fields = v["granted_scope"].split(",")
    out: dict = {"exists": True}  # the hold itself proves the record is kept
    data: dict = {}
    if fields != ["existence"]:
        c = connectors.get(hold["store"])
        try:
            if c is None:
                raise NotImplementedError
            data = c.peek(hold["pointer"], fields)
        except NotImplementedError:
            raise VaultError("this store cannot be read from here: a person must open it by hand and log it") from None
        out["fields"] = data
    conn.execute("UPDATE vault_requests SET reads = reads + 1 WHERE id = ?", (vid,))
    db.audit(conn, hold["request_id"], reader, "vault_record_read",
             {"vault_request": vid, "pointer": hold["pointer"], "fields_returned": sorted(data)})
    conn.commit()
    out["expires_at"] = v["expires_at"]
    return out
