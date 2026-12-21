"""Praxis (agent-factory) MongoDB connector.

Collections and the field that identifies the person come from the agent-factory code:

  sessions                  user_info.email, a2a_acting_user_email   (stores/session_store_mongo.py)
  agent_memories            user_id (an email; null for org-wide rows) (stores/memory_store.py)
  session_feedback          user_id                                   (stores/session_feedback_store.py)
  artifacts + artifact_fs   found through the session ids above       (stores/artifact_store.py)
  cli_gateway_audit         user_email                                (stores/cli_gateway_audit_store.py)
  users                     email                                     (stores/user_model.py)
  organization_memberships  user_email                                (stores/organization_membership_model.py)

Not covered: tool_executions has no person field, so it cannot be searched by person.

Two modes:
  mock  (default)  an in-memory fake Mongo (mongomock) loaded from mock_data/praxis.json.
  real             set PRAXIS_MONGO_URI (and PRAXIS_MONGO_DB). Discovery works with a read-only user.
                   Erase refuses to run unless ERASURE_DESK_ALLOW_REAL_ERASE=1 is also set.

Audit rows are kept (1 year, processing log) but the email is replaced with a keyed hash.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.connectors.base import Connector, Finding, Rec, fingerprint
from app import minimise
from app.matching import record_mentions

SEED_FILE = Path(__file__).resolve().parents[2] / "mock_data" / "praxis.json"

# (collection, query builder, record type, action, retention class, summary)
# Query builders get the lowercase email.
PERSON_RULES = [
    ("users", lambda e: {"email": e}, "user", "delete", "personal_data", "Praxis user account"),
    ("organization_memberships", lambda e: {"user_email": e}, "membership", "delete", "personal_data",
     "Membership of an organisation"),
    ("agent_memories", lambda e: {"user_id": e}, "memory", "delete", "personal_data",
     "Agent memory saved about or for the user"),
    ("session_feedback", lambda e: {"user_id": e}, "feedback", "delete", "personal_data", "Rating given on a chat session"),
    ("cli_gateway_audit", lambda e: {"user_email": e}, "audit_row", "hold", "processing_log",
     "Gateway audit row: held for the legal period, identity replaced by a keyed hash, then deleted"),
]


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
        q = {"$or": [{"user_info.email": email}, {"a2a_acting_user_email": email}]}
        return [d["session_id"] for d in self.db["sessions"].find(q, {"session_id": 1})]

    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        email = email.strip().lower()
        h = fingerprint(email)
        out: list[Finding] = []
        sids = self._session_ids(email)  # includes held sessions: their files must still be found
        held_sids = {d["session_id"] for d in self.db["sessions"].find({"session_id": {"$in": sids}, "restricted": True},
                                                                      {"session_id": 1})} if sids else set()
        dates = {d["session_id"]: d.get("last_active") for d in self.db["sessions"].find({"session_id": {"$in": sids}}, {"session_id": 1, "last_active": 1})} if sids else {}
        for sid in sids:
            if sid in held_sids:
                continue
            out.append(Finding(self.name, "session", f"praxis:sessions/{sid}", "email", h, "personal_data",
                               "Chat session with its full transcript", "delete", record_date=dates.get(sid)))
        for art in self.db["artifacts"].find({"session_id": {"$in": sids}, "restricted": {"$ne": True}}) if sids else []:
            out.append(Finding(self.name, "artifact", f"praxis:artifacts/{art['_id']}", "association", h, "personal_data",
                               "File created in one of the person's sessions (metadata and stored content)", "delete"))
        for coll, query, rtype, action, retention, summary in PERSON_RULES:
            for d in self.db[coll].find({**query(email), "restricted": {"$ne": True}}, {"_id": 1, "ts": 1}):
                ts = d.get("ts")
                out.append(Finding(self.name, rtype, f"praxis:{coll}/{d['_id']}", "email", h, retention,
                                   summary, action, record_date=ts.isoformat() if hasattr(ts, "isoformat") else ts))
        return out

    def iter_records(self) -> list:
        out = []
        for u in self.db["users"].find({}):
            out.append(Rec(self.name, f"praxis:users/{u['_id']}", "user", "personal_data", "Praxis user account", None, "delete",
                           emails=[u.get("email", "")], names=[u["name"]] if u.get("name") else [],
                           ids=[f"acct:{u['_id']}"], held=bool(u.get("restricted"))))
        for s in self.db["sessions"].find({}):
            email = (s.get("user_info") or {}).get("email") or s.get("a2a_acting_user_email") or ""
            out.append(Rec(self.name, f"praxis:sessions/{s['session_id']}", "session", "personal_data",
                           "Chat session with its full transcript", s.get("last_active"), "delete",
                           own_id=f"praxis:session:{s['session_id']}", emails=[email], held=bool(s.get("restricted"))))
        for a in self.db["artifacts"].find({}):
            out.append(Rec(self.name, f"praxis:artifacts/{a['_id']}", "artifact", "personal_data", "File created in a session",
                           None, "delete", links=[f"praxis:session:{a.get('session_id')}"], held=bool(a.get("restricted"))))
        for coll, query, rtype, action, retention, summary in PERSON_RULES:
            if coll == "users":
                continue
            field_ = next(iter(query("x")))  # the email field of this collection
            for d in self.db[coll].find({}):
                ts = d.get("ts")
                out.append(Rec(self.name, f"praxis:{coll}/{d['_id']}", rtype, retention, summary,
                               ts.isoformat() if hasattr(ts, "isoformat") else ts, "delete", emails=[d.get(field_, "")],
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
        if coll == "cli_gateway_audit":
            fields["user_email"] = pseudonym(email)  # log rows are kept without the identity; other records are kept as they are
        res = self.db[coll].update_one(key, {"$set": fields})
        if res.matched_count and minimise.mode() == "minimal" and coll != "cli_gateway_audit":
            doc = self.db[coll].find_one(key)
            if coll == "artifacts" and doc.get("content_ref"):
                self._delete_gridfs("artifact_fs", doc["content_ref"])   # the stored file goes; the metadata stub stays
            reduced = minimise.reduce(self.name, coll, {k: v for k, v in doc.items()})
            self.db[coll].replace_one(key, reduced)
        return "held" if res.matched_count else "not_found"

    def peek(self, pointer: str, fields: list[str]) -> dict:
        coll, rid = pointer.split(":", 1)[1].split("/", 1)
        key = {"session_id": rid} if coll == "sessions" else {"_id": self._id(coll, rid)}
        doc = self.db[coll].find_one(key)
        if doc is None:
            return {}
        return {k: str(doc[k]) for k in fields if k in doc and k not in {"_id", "restricted", "active", "keep_until"}}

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
        if coll == "artifacts" and doc.get("content_ref"):
            # Real Praxis stores the file in GridFS bucket 'artifact_fs'; delete that content first.
            self._delete_gridfs("artifact_fs", doc["content_ref"])
        self.db[coll].delete_one(key)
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
        gridfs.GridFSBucket(self.db, bucket_name=bucket).delete(self._id("artifact_fs", str(content_ref)))
