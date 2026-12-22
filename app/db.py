"""SQLite storage: requests, what discovery found, suppression list and the audit log.

One file (erasure_desk.db) next to the app. Open it with any SQLite viewer.
"""

from __future__ import annotations

import contextvars
import hashlib
import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone

DB_PATH = os.environ.get("ERASURE_DESK_DB", "erasure_desk.db")
# The name given by whoever is using the dashboard, for the request being served (None for timers and the mailbox).
SIGNED_IN: contextvars.ContextVar = contextvars.ContextVar("signed_in", default=None)
TRIGGER: contextvars.ContextVar = contextvars.ContextVar("trigger", default=None)   # the button or page behind it
RESPONSE_DAYS = 90  # deadline clock; confirm the exact period with counsel

# Request lifecycle. Each step is recorded in the audit log.
STATUSES = ["received", "verified", "discovered", "approved", "erased", "closed"]  # held records outlive "closed"

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL,
    phone TEXT,
    channel TEXT NOT NULL,          -- 'dashboard', 'dpo_email', 'self_service'
    request_type TEXT NOT NULL,     -- 'access', 'erasure' or 'unclear'
    status TEXT NOT NULL,
    received_at TEXT NOT NULL,
    due_at TEXT NOT NULL,
    subject TEXT,                   -- e.g. the DPO email subject line
    needs_attention TEXT,           -- why a person must look at this request (NULL = nothing to do)
    approved_hash TEXT,             -- fingerprint of the exact plan a person approved
    approved_by TEXT
);
CREATE TABLE IF NOT EXISTS manifest_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL REFERENCES requests(id),
    store TEXT, record_type TEXT, pointer TEXT, matched_on TEXT,
    value_hash TEXT, retention_class TEXT, summary TEXT,
    action TEXT,                    -- 'delete', 'redact' or 'hold'
    result TEXT,                    -- 'deleted', 'redacted', 'held', 'skipped_by_reviewer', ...
    confidence TEXT DEFAULT 'high',
    record_date TEXT,
    include_item INTEGER DEFAULT 1, -- reviewer's tick: 1 = act on this record
    hold_until TEXT
);
-- Records kept for a legal period. A timer deletes them when hold_until passes.
CREATE TABLE IF NOT EXISTS holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    store TEXT NOT NULL,
    pointer TEXT NOT NULL,
    retention_class TEXT NOT NULL,
    basis TEXT NOT NULL,
    held_at TEXT NOT NULL,
    hold_until TEXT NOT NULL,
    status TEXT NOT NULL,            -- 'held' or 'deleted'
    deleted_at TEXT
);
-- Locked vault: held records stay sealed. Anyone who needs to look must ask, and a higher authority must approve.
CREATE TABLE IF NOT EXISTS vault_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    hold_id INTEGER NOT NULL,
    requester TEXT NOT NULL,
    legal_basis TEXT NOT NULL,       -- which authority or law asks, e.g. "court order 123/2027" or "Board notice"
    scope TEXT NOT NULL,             -- 'existence' or a comma list of field names: the minimum needed
    granted_scope TEXT,              -- what the approver actually allowed (never wider than scope)
    status TEXT NOT NULL,            -- requested, approved, denied, expired
    created_at TEXT NOT NULL,
    approver TEXT,
    decided_at TEXT,
    decision_note TEXT,
    expires_at TEXT,
    reads INTEGER NOT NULL DEFAULT 0,
    requested_hours INTEGER NOT NULL DEFAULT 24
);
-- Hashed identifiers of erased people, so they are not imported again. No readable data.
CREATE TABLE IF NOT EXISTS suppression (
    value_hash TEXT PRIMARY KEY,
    kind TEXT NOT NULL,             -- 'email' or 'phone'
    request_id INTEGER,
    added_at TEXT NOT NULL
);
-- Emails already handled, so the mailbox can be polled again and again safely.
CREATE TABLE IF NOT EXISTS inbox_seen (
    message_id TEXT PRIMARY KEY,
    request_id INTEGER,
    at TEXT NOT NULL,
    outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,             -- 'personal_data', 'vendors', 'retention'
    roots TEXT NOT NULL,
    at TEXT NOT NULL,
    results TEXT NOT NULL           -- JSON
);
-- Held records moved out of their store: an encrypted copy, its checksum, and when the hold timer destroyed it.
-- See app/vault.py. The ciphertext is NULL once destroyed; the row stays as proof of what was kept and when it went.
CREATE TABLE IF NOT EXISTS vault_copies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER,
    store TEXT NOT NULL,
    pointer TEXT NOT NULL,
    copy_mode TEXT NOT NULL,         -- 'full' or 'minimal' (ERASURE_DESK_HELD_COPY when the copy was made)
    ciphertext BLOB,
    sha256 TEXT NOT NULL,            -- of the plaintext, checked on every read
    linked INTEGER DEFAULT 0,        -- linked records carried inside the copy
    created_at TEXT NOT NULL,
    destroyed_at TEXT
);
-- Steps a person does by hand in another system (ad platforms), tracked until done. See app/ad_audiences.py.
CREATE TABLE IF NOT EXISTS manual_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    platform TEXT NOT NULL,          -- 'hubspot_source', 'google', 'linkedin', 'meta'
    title TEXT NOT NULL,
    in_source TEXT,                  -- was the person on a source list for this platform: 'yes', 'no', 'unknown'
    status TEXT NOT NULL,            -- 'open', 'done', 'not_applicable'
    created_at TEXT NOT NULL,
    done_by TEXT,
    done_at TEXT,
    note TEXT,
    UNIQUE (request_id, platform)
);
-- Append-only: the app only ever INSERTs here. Triggers block edits and deletes.
CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_events
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
-- Tamper check: each entry's hash covers the entry and the hash before it, so an edit, removal or insert shows up.
CREATE TABLE IF NOT EXISTS audit_chain (
    event_id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS chain_no_update BEFORE UPDATE ON audit_chain
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS chain_no_delete BEFORE DELETE ON audit_chain
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""

# Columns added after the first version, so older database files keep working.
_ADDED_COLUMNS = {
    "requests": {"subject": "TEXT", "needs_attention": "TEXT", "approved_hash": "TEXT", "approved_by": "TEXT",
                 "aliases": "TEXT", "seeds": "TEXT"},
    "manifest_items": {"action": "TEXT", "result": "TEXT", "confidence": "TEXT DEFAULT 'high'", "record_date": "TEXT",
                       "include_item": "INTEGER DEFAULT 1", "hold_until": "TEXT", "hops": "TEXT", "score": "REAL", "note": "TEXT",
                       "version": "TEXT", "hint": "TEXT"},   # the record's last-modified stamp when the plan was made (see erase)
    "holds": {"frozen_reason": "TEXT", "restricted": "INTEGER DEFAULT 1",   # restricted 0: could not be locked in its store
              "kept_in": "TEXT DEFAULT 'store'", "vault_copy_id": "INTEGER"},  # 'vault': removed from the store, copy in the vault
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    had_chain = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'audit_chain'").fetchone()
    conn.executescript(SCHEMA)
    for table, cols in _ADDED_COLUMNS.items():
        have = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, typ in cols.items():
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    if not had_chain:
        _seal_earlier_entries(conn)
    return conn


def _link_hash(previous: str, row) -> str:
    parts = [previous, row["id"], row["request_id"], row["at"], row["actor"], row["action"], row["detail"]]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _seal(conn, event_id: int) -> None:
    last = conn.execute("SELECT hash FROM audit_chain ORDER BY event_id DESC LIMIT 1").fetchone()
    row = conn.execute("SELECT * FROM audit_events WHERE id = ?", (event_id,)).fetchone()
    conn.execute("INSERT INTO audit_chain (event_id, hash) VALUES (?,?)", (event_id, _link_hash(last[0] if last else "", row)))


def _seal_earlier_entries(conn) -> None:
    """Runs once, when a database from before the tamper check is first opened. Says so in the log itself."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    earlier = []
    if not conn.execute("SELECT 1 FROM audit_chain LIMIT 1").fetchone():
        earlier = [r[0] for r in conn.execute("SELECT id FROM audit_events ORDER BY id")]
        for event_id in earlier:
            _seal(conn, event_id)
    if earlier:
        audit(conn, None, "system", "log_sealed", {"earlier_events": len(earlier)})
    conn.commit()


def audit(conn, request_id, actor, action, detail=None):
    me = SIGNED_IN.get()
    if me and me.casefold() != str(actor).casefold():   # a typed or automatic name: also say who was at the keyboard
        detail = {**(detail or {}), "signed_in": me}
    if TRIGGER.get():
        detail = {**(detail or {}), "trigger": TRIGGER.get()}
    cur = conn.execute(   # the insert takes the write lock, so no one else can add an entry before this one is sealed
        "INSERT INTO audit_events (request_id, at, actor, action, detail) VALUES (?,?,?,?,?)",
        (request_id, now(), actor, action, json.dumps(detail) if detail else None),
    )
    _seal(conn, cur.lastrowid)


def _check_checkpoints(events, chain) -> str:
    """Each time the log passes, its latest fingerprint is noted in a file beside the database. A later log that no longer
    contains that fingerprint was cut short or rebuilt."""
    path, head = DB_PATH + ".checkpoints", max(chain)
    log = events[min(events)]["at"]   # which log this is, so a fresh database is not compared with an old one
    try:
        with open(path) as f:
            seen = [line.split() for line in f if line.strip()]
    except FileNotFoundError:
        seen = []
    for name, event_id, fingerprint in seen:
        if name == log and chain.get(int(event_id)) != fingerprint:
            return f"the log no longer matches what was seen at entry {event_id}: it was cut short or rewritten"
    if [log, str(head), chain[head]] not in seen:
        with open(path, "a") as f:
            f.write(f"{log} {head} {chain[head]}\n")
    return ""


def check_audit_log(conn) -> dict:
    """Recomputes the chain and compares it with earlier checkpoints. {'ok', 'entries', 'head', 'problem'}. Someone who
    can rewrite both the database and the checkpoint file is only caught by comparing with an earlier CSV export."""
    events = {r["id"]: r for r in conn.execute("SELECT * FROM audit_events")}
    chain = dict(conn.execute("SELECT event_id, hash FROM audit_chain").fetchall())
    previous, problem = "", ""
    for event_id in sorted(set(events) | set(chain)):
        if event_id not in events:
            problem = f"entry {event_id} has been removed"
        elif event_id not in chain:
            problem = f"entry {event_id} was added outside the desk"
        elif _link_hash(previous, events[event_id]) != chain[event_id]:
            problem = f"entry {event_id}, or the one before it, has been changed or removed"
        if problem:
            break
        previous = chain[event_id]
    if not problem and events:
        problem = _check_checkpoints(events, chain)
    return {"ok": not problem, "entries": len(events), "head": previous, "problem": problem}


def set_status(conn, request_id, status):
    conn.execute("UPDATE requests SET status = ? WHERE id = ?", (status, request_id))


def flag(conn, request_id, reason: str):
    """Marks a request as needing a person. The queue shows on the home page."""
    conn.execute("UPDATE requests SET needs_attention = ? WHERE id = ?", (reason, request_id))
    audit(conn, request_id, "automation", "needs_attention", {"reason": reason})


def get_request(conn, request_id):
    return conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()


def identifiers(req) -> list[str]:
    """The requester's email plus any other addresses a person confirmed belong to the same individual."""
    extra = [a.strip().lower() for a in (req["aliases"] or "").split(",") if a.strip()]
    main = (req["email"] or "").strip().lower()
    return ([main] if main else []) + [a for a in extra if a != main]   # a name- or phone-only request has no email


def add_alias(conn, rid: int, alias: str, proof: str, actor: str) -> None:
    """A person confirms another address belongs to the requester, and says how control of it was shown."""
    req = get_request(conn, rid)
    alias = (alias or "").strip().lower()
    if req is None or req["status"] not in ("received", "verified", "discovered"):
        raise ValueError("addresses can only be added before the deletion is approved")
    if "@" not in alias or " " in alias or alias.count("@") != 1:
        raise ValueError("that is not an email address")
    if len((proof or "").strip()) < 10:
        raise ValueError("say how the person showed they control that address (for example: replied from it)")
    if alias in identifiers(req):
        raise ValueError("that address is already on the request")
    aliases = [a for a in (req["aliases"] or "").split(",") if a] + [alias]
    conn.execute("UPDATE requests SET aliases = ? WHERE id = ?", (",".join(aliases), rid))
    audit(conn, rid, actor, "alias_added", {"alias_hash": __import__("hashlib").sha256(alias.encode()).hexdigest()[:12],
                                           "proof": proof.strip()[:200]})
    conn.commit()


def create_request(conn, email, phone, channel, request_type, actor, subject=None, asked_because="") -> int:
    received = datetime.now(timezone.utc)
    cur = conn.execute(
        "INSERT INTO requests (email, phone, channel, request_type, status, received_at, due_at, subject) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (email.strip().lower(), (phone or "").strip() or None, channel, request_type, "received",
         received.isoformat(timespec="seconds"),
         (received + timedelta(days=RESPONSE_DAYS)).isoformat(timespec="seconds"), subject),
    )
    rid = cur.lastrowid
    audit(conn, rid, actor, "request_received", {"channel": channel, "type": request_type,
                                              **({"asked_because": asked_because} if asked_because else {})})
    conn.commit()
    return rid


def days_left(due_at: str) -> int:
    due = datetime.fromisoformat(due_at)
    return (due - datetime.now(timezone.utc)).days


def seeds(req) -> dict:
    """Extra things the person gave us besides the email: names and addresses (searched as weak identifiers)."""
    import json
    try:
        s = json.loads(req["seeds"]) if req["seeds"] else {}
    except (KeyError, IndexError, ValueError):
        s = {}
    return {"names": list(s.get("names", [])), "addresses": list(s.get("addresses", [])),
            "details": list(s.get("details", []))}


def set_seeds(conn, rid: int, names=(), addresses=(), actor: str = "system", details=()) -> None:
    import json
    names, addresses = [n.strip() for n in names if n.strip()], [a.strip() for a in addresses if a.strip()]
    conn.execute("UPDATE requests SET seeds = ? WHERE id = ?",
                 (json.dumps({"names": names, "addresses": addresses, "details": list(details)}), rid))
    # counts and kinds only: the values themselves never go into the audit log
    audit(conn, rid, actor, "seeds_set", {"names": len(names), "addresses": len(addresses),
                                          **({"details": sorted(d["key"] or "value" for d in details)} if details else {})})
    conn.commit()
