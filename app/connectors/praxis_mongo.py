"""Praxis (agent-factory) MongoDB connector.

Collections and the field that identifies the person come from the agent-factory code:

  sessions                  user_info.email, a2a_acting_user_email   (stores/session_store_mongo.py)
  agent_memories            user_id (an email; null for org-wide rows) (stores/memory_store.py)
  session_feedback          user_id                                   (stores/session_feedback_store.py)
  artifacts + artifact_fs   found through the session ids above       (stores/artifact_store.py)
  cli_gateway_audit         user_email                                (stores/cli_gateway_audit_store.py)
  users                     email                                     (stores/user_model.py)
  organization_memberships  user_email                                (stores/organization_membership_model.py)
  raptor_command_log        user_email, else session_id               (stores/raptor_command_log_store.py)
  repository_access_logs    user_email                                (stores/repository_store.py)
  tool_executions           no person field                           (stores/tool_execution_store.py)

Log text: a row that is not the person's but quotes their address (command, error output) has the address taken out.
tool_executions can only be found that way. A tool run that does not quote the address cannot be tied to anyone: the
row holds only organisation, tool, agent, outcome and time.

Praxis itself drops raptor_command_log and tool_executions rows after 90 days (TTL index). A hold set here does not
stop that.

Two modes:
  mock  (default)  an in-memory fake Mongo (mongomock) loaded from mock_data/praxis.json.
  real             set PRAXIS_MONGO_URI (and PRAXIS_MONGO_DB). Discovery works with a read-only user.
                   Erase refuses to run unless ERASURE_DESK_ALLOW_REAL_ERASE=1 is also set.

Personal data (accounts, memberships, sessions, files, memories, feedback) is deleted at once, with no copy in the desk's
vault: class "erase_now" in app/retention_policy.py. Audit rows are kept in Praxis (1 year, processing log), marked
'restricted' (a flag Praxis itself does not read), with the email replaced by a keyed hash. A session that belongs to
someone else but ran on this person's behalf is shared: it stays, and only this person's address is taken out of it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.connectors.base import Connector, Finding, Rec, fingerprint
from app import minimise
from app.matching import email_pattern, normalise, record_mentions

SEED_FILE = Path(__file__).resolve().parents[2] / "mock_data" / "praxis.json"

# (collection, query builder, record type, action, retention class, summary)
# Query builders get what _exact() returns: the whole address, in any upper/lower case.
PERSON_RULES = [
    ("users", lambda e: {"email": e}, "user", "delete", "erase_now", "Praxis user account"),
    ("organization_memberships", lambda e: {"user_email": e}, "membership", "delete", "erase_now",
     "Membership of an organisation"),
    ("agent_memories", lambda e: {"user_id": e}, "memory", "delete", "erase_now",
     "Agent memory saved about or for the user"),
    ("session_feedback", lambda e: {"user_id": e}, "feedback", "delete", "erase_now", "Rating given on a chat session"),
    ("cli_gateway_audit", lambda e: {"user_email": e}, "audit_row", "hold", "processing_log",
     "Gateway audit row: held for the legal period, identity replaced by a keyed hash, then deleted"),
    ("raptor_command_log", lambda e: {"user_email": e}, "command_log", "delete", "processing_log",
     "Command the agent ran for this person: held with the identity replaced by a keyed hash (Praxis drops it after 90 days)"),
    ("repository_access_logs", lambda e: {"user_email": e}, "access_log", "delete", "processing_log",
     "Repository access check: held for the legal period, identity replaced by a keyed hash, then deleted"),
]

# Free text in logs that can quote a person's address.
LOG_TEXT = {"cli_gateway_audit": ("args", "error_summary"), "raptor_command_log": ("command", "stderr", "error"),
            "repository_access_logs": ("error_message",), "tool_executions": ("error_summary",)}
# Log rows of other people searched for mentions. Gateway audit arguments are nested, so they are not searched.
MENTIONS = ("raptor_command_log", "repository_access_logs", "tool_executions")
NO_EMAIL = {"$in": [None, ""]}


# The field that dates a record, where Praxis has one. Retention runs from it; anything else runs from today.
DATE_FIELDS = {"cli_gateway_audit": ("ts",), "raptor_command_log": ("executed_at",),
               "repository_access_logs": ("checked_at",), "tool_executions": ("executed_at",), "session_feedback": ("timestamp",), "sessions": ("updated_at", "last_active")}


def _exact(email: str):
    """Matches the whole address in any case: Praxis lowercases it on users and memberships, but not in the other stores."""
    return re.compile("^" + re.escape(email.strip()) + "$", re.I)


def _date(coll: str, doc: dict) -> str | None:
    v = next((doc[f] for f in DATE_FIELDS.get(coll, ()) if doc.get(f)), None)
    return v.isoformat() if hasattr(v, "isoformat") else v


def _shared(session: dict, email: str) -> bool:
    """True when the session is someone else's and only acted on this person's behalf (a2a_acting_user_email)."""
    owner = normalise((session.get("user_info") or {}).get("email"))
    return bool(owner) and owner != normalise(email)


def _swap(value, email: str, new: str):
    """The same value with every mention of the email replaced, at any depth (audit rows keep the call's arguments)."""
    if isinstance(value, dict):
        return {k: _swap(v, email, new) for k, v in value.items()}
    if isinstance(value, list):
        return [_swap(v, email, new) for v in value]
    return email_pattern(email).sub(new, value) if isinstance(value, str) else value


def pseudonym(value: str) -> str:
    """Keyed hash used to replace an email in rows we must keep. Set ERASURE_DESK_PSEUDO_KEY in real use."""
    key = os.environ.get("ERASURE_DESK_PSEUDO_KEY", "dev-only-key-change-me").encode()
    return "pseud:" + hmac.new(key, value.strip().lower().encode(), hashlib.sha256).hexdigest()[:20]


class PraxisMongoConnector(Connector):
    name = "praxis"
    read_only = True

    def __init__(self, client=None, db_name: str | None = None, seed: Path = SEED_FILE):
        self.seed = seed
        self.mock = client is None and not os.environ.get("PRAXIS_MONGO_URI")
        if client is None and not self.mock:
            from pymongo import MongoClient  # only needed for real mode
            client = MongoClient(os.environ["PRAXIS_MONGO_URI"])
            db_name = db_name or os.environ.get("PRAXIS_MONGO_DB", "aiagents")
        if client is None:
            import mongomock
            client = mongomock.MongoClient()
        self.client, self.db_name = client, db_name or "aiagents"
        if self.mock:
            self.reset()

    @property
    def can_erase(self) -> bool:
        return self.mock or os.environ.get("ERASURE_DESK_ALLOW_REAL_ERASE") == "1"

    @property
    def db(self):
        return self.client[self.db_name]

    def reset(self) -> None:
        """Mock mode only: reload the fake data."""
        self.client.drop_database(self.db_name)
        data = json.loads(self.seed.read_text())
        for coll, docs in data.items():
            if not coll.startswith("_") and docs:
                self.db[coll].insert_many([dict(d) for d in docs])

    # --- discovery ---------------------------------------------------------
    def _session_ids(self, email: str) -> list[str]:
        q = {"$or": [{"user_info.email": _exact(email)}, {"a2a_acting_user_email": _exact(email)}]}
        return [d["session_id"] for d in self.db["sessions"].find(q, {"session_id": 1})]

    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        email = email.strip().lower()
        h = fingerprint(email)
        out: list[Finding] = []
        sids = self._session_ids(email)  # includes held sessions: their files must still be found
        held_sids = {d["session_id"] for d in self.db["sessions"].find({"session_id": {"$in": sids}, "restricted": True},
                                                                      {"session_id": 1})} if sids else set()
        meta = {d["session_id"]: d for d in self.db["sessions"].find({"session_id": {"$in": sids}}, {
            "session_id": 1, "updated_at": 1, "last_active": 1, "user_info.email": 1})} if sids else {}
        shared = {sid for sid, d in meta.items() if _shared(d, email)}
        for sid in sids:
            if sid in held_sids:
                continue
            if sid in shared:
                out.append(Finding(self.name, "session", f"praxis:sessions/{sid}", "email", h, "erase_now",
                                   "Someone else's chat session that ran on this person's behalf: their address is taken out",
                                   "redact", record_date=_date("sessions", meta[sid])))
                continue
            out.append(Finding(self.name, "session", f"praxis:sessions/{sid}", "email", h, "erase_now",
                               "Chat session with its full transcript", "delete", record_date=_date("sessions", meta.get(sid, {}))))
        sids = [s for s in sids if s not in shared]   # the files of a shared session belong to its owner
        for art in self.db["artifacts"].find({"session_id": {"$in": sids}, "restricted": {"$ne": True}}) if sids else []:
            out.append(Finding(self.name, "artifact", f"praxis:artifacts/{art['_id']}", "association", h, "erase_now",
                               "File created in one of the person's sessions (metadata and stored content)", "delete"))
        for coll, query, rtype, action, retention, summary in PERSON_RULES:
            for d in self.db[coll].find({**query(_exact(email)), "restricted": {"$ne": True}}, {"_id": 1, "ts": 1, "timestamp": 1}):
                out.append(Finding(self.name, rtype, f"praxis:{coll}/{d['_id']}", "email", h, retention,
                                   summary, action, record_date=_date(coll, d)))
        # Commands logged without an address, run in one of the person's own sessions.
        for d in self.db["raptor_command_log"].find(
                {"session_id": {"$in": sids}, "user_email": NO_EMAIL, "restricted": {"$ne": True}}) if sids else []:
            out.append(Finding(self.name, "command_log", f"praxis:raptor_command_log/{d['_id']}", "association", h,
                               "processing_log", "Command run in one of the person's sessions: held for the legal period",
                               "delete", record_date=_date("raptor_command_log", d)))
        listed = {f.pointer for f in out}
        for coll in MENTIONS:
            query = {"$or": [{f: email_pattern(email)} for f in LOG_TEXT[coll]]}
            for d in self.db[coll].find(query):
                pointer = f"praxis:{coll}/{d['_id']}"
                if pointer not in listed:
                    out.append(Finding(self.name, "log_mention", pointer, "email", h, "processing_log",
                                       "Log row that quotes this person's address: the address is taken out", "redact",
                                       record_date=_date(coll, d)))
        return out

    def iter_records(self) -> list:
        out = []
        for u in self.db["users"].find({}):
            out.append(Rec(self.name, f"praxis:users/{u['_id']}", "user", "erase_now", "Praxis user account", None, "delete",
                           emails=[u.get("email", "")], names=[u["name"]] if u.get("name") else [],
                           ids=[f"acct:{u['_id']}"], held=bool(u.get("restricted"))))
        for s in self.db["sessions"].find({}, {"session_id": 1, "user_info.email": 1, "a2a_acting_user_email": 1, "updated_at": 1,
                                               "last_active": 1, "restricted": 1}):   # never the transcripts: they are large
            email = (s.get("user_info") or {}).get("email") or s.get("a2a_acting_user_email") or ""
            out.append(Rec(self.name, f"praxis:sessions/{s['session_id']}", "session", "erase_now",
                           "Chat session with its full transcript", _date("sessions", s), "delete",
                           own_id=f"praxis:session:{s['session_id']}", emails=[email], held=bool(s.get("restricted"))))
        for a in self.db["artifacts"].find({}):
            out.append(Rec(self.name, f"praxis:artifacts/{a['_id']}", "artifact", "erase_now", "File created in a session",
                           None, "delete", links=[f"praxis:session:{a.get('session_id')}"], held=bool(a.get("restricted"))))
        for coll, query, rtype, action, retention, summary in PERSON_RULES:
            if coll == "users":
                continue
            field_ = next(iter(query("x")))  # the email field of this collection
            for d in self.db[coll].find({}):
                email = d.get(field_) or ""
                links = [f"praxis:session:{d['session_id']}"] if coll == "raptor_command_log" and not email and d.get("session_id") else []
                out.append(Rec(self.name, f"praxis:{coll}/{d['_id']}", rtype, retention, summary,
                               _date(coll, d), "delete", emails=[email], links=links,
                               held=bool(d.get("restricted"))))
        return out

    def leftover_scan(self, email: str, phone: str | None = None) -> list[str]:
        """Mock mode: searches every field of every document. (Real mode needs a per-collection plan, see design doc.)"""
        if not self.mock:
            return []
        hits = []
        needle = email.strip().lower()
        for coll in self.db.list_collection_names():
            for d in self.db[coll].find({}):
                if record_mentions(json.loads(json.dumps(d, default=str)), needle):
                    rid = d.get("session_id") if coll == "sessions" else d.get("_id")  # same id discover() uses
                    hits.append(f"praxis:{coll}/{rid}")
        return hits

    def lock(self, pointer: str, email: str, until: str) -> str:
        """Hold one audit row: replace the email with a keyed hash and mark it restricted until `until`."""
        if not self.can_erase:
            raise PermissionError("Real Praxis changes are switched off. Set ERASURE_DESK_ALLOW_REAL_ERASE=1 after review.")
        coll, rid = pointer.split(":", 1)[1].split("/", 1)
        key = {"session_id": rid} if coll == "sessions" else {"_id": self._id(coll, rid)}
        fields = {"restricted": True, "active": False, "keep_until": until}
        if coll in LOG_TEXT:   # log rows are kept without the identity; other records are kept as they are
            row = self.db[coll].find_one(key) or {}
            if row.get("user_email"):
                fields["user_email"] = pseudonym(email)
            for f in LOG_TEXT[coll]:   # arguments, command and error text can name the person too
                if row.get(f):
                    fields[f] = _swap(row[f], email, pseudonym(email))
        res = self.db[coll].update_one(key, {"$set": fields})
        if res.matched_count and minimise.mode() == "minimal" and coll != "cli_gateway_audit":
            doc = self.db[coll].find_one(key)
            if coll == "artifacts" and doc.get("content_ref"):
                self._delete_gridfs("artifact_fs", doc["content_ref"])   # the stored file goes; the metadata stub stays
            reduced = minimise.reduce(self.name, coll, {k: v for k, v in doc.items()})
            self.db[coll].replace_one(key, reduced)
        return "held" if res.matched_count else "not_found"

    def raw_records(self) -> dict:
        out = {}
        for coll in ["users", "sessions", "artifacts"] + [c for c, *_ in PERSON_RULES if c != "users"]:
            # never the transcripts: they are large, and a detail is matched against fields, not chat text
            for d in self.db[coll].find({}, {"messages": 0, "history": 0, "content": 0}):
                rid = d.get("session_id") if coll == "sessions" else d.get("_id")
                out[f"praxis:{coll}/{rid}"] = {**d, "_id": str(d.get("_id")), "id": str(rid)}
        return out

    def versions(self, pointers: list[str]) -> dict:
        out = {}
        for p in pointers:
            coll, rid = p.split(":", 1)[1].split("/", 1)
            key = {"session_id": rid} if coll == "sessions" else {"_id": self._id(coll, rid)}
            doc = self.db[coll].find_one(key)
            if doc is not None:
                out[p] = self.content_stamp(doc)
        return out

    def peek(self, pointer: str, fields: list[str]) -> dict:
        coll, rid = pointer.split(":", 1)[1].split("/", 1)
        key = {"session_id": rid} if coll == "sessions" else {"_id": self._id(coll, rid)}
        doc = self.db[coll].find_one(key)
        if doc is None:
            return {}
        return {k: str(doc[k]) for k in fields if k in doc and k not in {"_id", "restricted", "active", "keep_until"}}

    def children(self, pointer: str) -> list[str]:
        """The files of a session. They can only be found through it, so it must not be deleted while one is left behind."""
        coll, rid = pointer.split(":", 1)[1].split("/", 1)
        if coll != "sessions":
            return []
        files = [f"praxis:artifacts/{a['_id']}" for a in self.db["artifacts"].find({"session_id": rid}, {"_id": 1})]
        # a command logged without an address is also only findable through its session
        return files + [f"praxis:raptor_command_log/{d['_id']}" for d in
                        self.db["raptor_command_log"].find({"session_id": rid, "user_email": NO_EMAIL}, {"_id": 1})]

    # --- erase ---------------------------------------------------------------
    def erase(self, pointer: str, action: str, email: str, phone: str | None) -> str:
        if not self.can_erase:
            raise PermissionError("Real Praxis erase is switched off. Set ERASURE_DESK_ALLOW_REAL_ERASE=1 after review.")
        _, rest = pointer.split(":", 1)
        coll, rid = rest.split("/", 1)
        key = {"session_id": rid} if coll == "sessions" else {"_id": self._id(coll, rid)}
        doc = self.db[coll].find_one(key)
        if doc is None:
            return "not_found"
        if action == "redact":
            changed = {k: new for k, v in doc.items() if k != "_id" and (new := _swap(v, email, "[redacted]")) != v}
            if changed:
                self.db[coll].update_one(key, {"$set": changed})
            return "redacted"
        self.db[coll].delete_one(key)
        if coll == "artifacts" and doc.get("content_ref"):
            try:   # the file itself is in GridFS bucket 'artifact_fs'
                self._delete_gridfs("artifact_fs", doc["content_ref"])
            except Exception:
                self.db[coll].insert_one(doc)   # keep the file findable, so the next run can finish the job
                raise
        return "deleted"

    def _id(self, coll: str, rid: str):
        """Real Praxis uses ObjectIds for some collections; mock uses strings."""
        if self.mock:
            return rid
        from bson import ObjectId
        try:
            return ObjectId(rid)
        except Exception:
            return rid

    def _delete_gridfs(self, bucket: str, content_ref) -> None:
        if self.mock:
            return
        import gridfs
        from gridfs.errors import NoFile
        try:
            gridfs.GridFSBucket(self.db, bucket_name=bucket).delete(self._id("artifact_fs", str(content_ref)))
        except NoFile:
            pass   # already gone
