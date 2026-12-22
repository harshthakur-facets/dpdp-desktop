"""The locked vault: records held under legal retention stay sealed.

Normal screens and searches never show a held record (discovery skips them, the holds page lists only a pointer).
To look at one, a person files a request that names who asks, the legal basis (which authority or law) and the
minimum scope (which fields). A DIFFERENT, higher-authority person approves or denies. If approved, the read is
time-limited, shows only the granted fields, and every request, decision and read goes to the audit log.

Held records are MOVED here: erase() takes a full copy of the record (and the records linked to it, as they are at that
moment), encrypts it, writes it, reads it back and checks it, and only then deletes the record from its store. A copy
that cannot be written or checked stops the delete of that record. The hold timer destroys the copy on its date. Nothing
here ever writes a record back into a store: a released copy is only shown to the person who asked.

Encryption: Fernet (AES-128-CBC with HMAC-SHA256) from the `cryptography` package. The key comes from
ERASURE_DESK_VAULT_KEY (a Fernet key), or from a key file created once next to the database (vault.key, mode 600). Keep
that key out of backups of the database, or a copy of both together can be read.

Roles (environment variables, comma-separated emails or names):
  ERASURE_DESK_VAULT_APPROVERS  higher authority who may release. Empty means NOBODY can release (fails closed).
  ERASURE_DESK_APPROVERS        the DPO(s) who approve deletions. They may NOT approve vault releases:
                                the two roles stay separate.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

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
    if fields != ["existence"] and hold["kept_in"] == "vault":
        rec = get(conn, hold["vault_copy_id"])["record"]      # shown to the reader only; never written back to a store
        data = {k: rec[k] for k in fields if k in rec}
        out["fields"] = data
    elif fields != ["existence"]:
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


# --- the encrypted store of held copies -----------------------------------------------------------------------------

def _fernet():
    from cryptography.fernet import Fernet
    key = os.environ.get("ERASURE_DESK_VAULT_KEY", "").strip()
    if not key:
        path = Path(os.environ.get("ERASURE_DESK_VAULT_KEY_FILE") or Path(db.DB_PATH).resolve().parent / "vault.key")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        key = path.read_text().strip()
    return Fernet(key.encode())


def _canonical(snapshot: dict) -> bytes:
    return json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str).encode()


def put(conn, request_id, store: str, pointer: str, snapshot: dict, copy_mode: str) -> int:
    """Encrypts and stores one copy, then reads it back and checks it. Returns the copy's id. Raises VaultError (and
    leaves no row behind) if the copy cannot be written, decrypted or does not match what was taken."""
    if not isinstance(snapshot, dict) or not snapshot.get("record"):
        raise VaultError(f"the copy of {pointer} is empty")
    plain = _canonical(snapshot)
    digest = hashlib.sha256(plain).hexdigest()
    cid = None
    try:
        token = _fernet().encrypt(plain)
        cur = conn.execute("INSERT INTO vault_copies (request_id, store, pointer, copy_mode, ciphertext, sha256, linked, created_at) "
                           "VALUES (?,?,?,?,?,?,?,?)", (request_id, store, pointer, copy_mode, token, digest,
                                                        len(snapshot.get("linked") or []), db.now()))
        cid = cur.lastrowid
        back = get(conn, cid)                      # round trip: decrypt what is stored and compare it with what was taken
        if _canonical(back) != plain:
            raise VaultError("the stored copy differs from the record")
    except VaultError:
        if cid is not None:
            conn.execute("DELETE FROM vault_copies WHERE id = ?", (cid,))
        raise
    except Exception as e:
        if cid is not None:
            conn.execute("DELETE FROM vault_copies WHERE id = ?", (cid,))
        raise VaultError(f"could not write the vault copy of {pointer} ({type(e).__name__})") from None
    return cid


def get(conn, copy_id: int) -> dict:
    """Decrypts one copy and checks its checksum. Internal: people read copies only through read() and its approvals."""
    row = conn.execute("SELECT * FROM vault_copies WHERE id = ?", (copy_id,)).fetchone()
    if row is None or row["ciphertext"] is None:
        raise VaultError("that vault copy does not exist or has been destroyed")
    try:
        plain = _fernet().decrypt(bytes(row["ciphertext"]))
    except Exception:
        raise VaultError("the vault copy cannot be decrypted (wrong key or damaged)") from None
    if hashlib.sha256(plain).hexdigest() != row["sha256"]:
        raise VaultError("the vault copy fails its checksum")
    return json.loads(plain)


def destroy(conn, copy_id: int) -> None:
    """The hold timer's delete: the encrypted content goes; the row stays as proof of what was kept and when it went."""
    conn.execute("UPDATE vault_copies SET ciphertext = NULL, destroyed_at = ? WHERE id = ?", (db.now(), copy_id))


def snapshot_of(c, pointer: str):
    """The store's full copy of one record (and what is linked to it), cut down if ERASURE_DESK_HELD_COPY=minimal.
    None when the store cannot move this record into the vault (it is then held in place, as before)."""
    from app import minimise
    if not can_move(c, pointer):
        return None
    snap = c.snapshot(pointer)
    if snap is None:
        return None
    if minimise.mode() == "minimal" and not snap.get("reduced"):
        coll = snap.get("collection", "")
        snap = {**snap, "record": minimise.reduce(c.name, coll, snap["record"]),
                "linked": [{**l, "record": minimise.reduce(c.name, l.get("collection", ""), l.get("record") or {})}
                           for l in snap.get("linked") or []]}
    return snap


def can_move(c, pointer: str) -> bool:
    """True when held records of this kind are moved into the vault and deleted from their store. Off (held in place,
    the older behaviour) with ERASURE_DESK_HOLD_IN=store, for a store without a snapshot, or a record shared with others."""
    if os.environ.get("ERASURE_DESK_HOLD_IN", "vault").strip().lower() == "store":
        return False
    if c is None or not getattr(c, "can_erase", False) or "#" in pointer:
        return False
    fn = getattr(c, "can_vault", None)
    try:
        return bool(fn(pointer)) if fn else False
    except Exception:
        return False
