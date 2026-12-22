"""Held copies: full or minimal.

When a record is held for its legal period, the tool can keep it whole ("full", the default) or cut it down to what is
needed as evidence that it existed and when ("minimal"): its id, dates, links to the records around it, and a keyed hash
instead of the person's email. Names, phone numbers, addresses, job titles, message and note text and stored files are
dropped for good.

Which is right is a legal call: Rule 8(3) says to RETAIN the data, so cutting content may keep less than the rule asks.
Cutting it is irreversible, so the default stays "full". Switch with ERASURE_DESK_HELD_COPY=minimal.

Never cut down: invoices and other billing or tax records (kept whole by law) and processing logs (the log row itself is
what must be kept; its identity is already replaced by a keyed hash).
"""

from __future__ import annotations

import os

# (store, collection) -> fields kept. Anything else is removed from the held copy.
KEEP = {
    ("hubspot", "contacts"): {"id", "last_activity", "hs_email_optout", "email"},
    ("hubspot", "calls"): {"id", "contact_id", "date"},
    ("hubspot", "notes"): {"id", "contact_id", "date"},
    ("hubspot", "emails"): {"id", "contact_id", "date"},      # live HubSpot only (the mock has no emails, meetings, tasks)
    ("hubspot", "meetings"): {"id", "contact_id", "date"},
    ("hubspot", "tasks"): {"id", "contact_id", "date"},
    ("smartlead", "leads"): {"id", "last_activity", "campaign", "email"},
    ("smartlead", "messages"): {"id", "lead_id", "direction", "date"},
    ("clickup", "comments"): {"id", "task_id", "date", "author"},
    ("billing", "customers"): {"id", "last_activity", "email"},
    ("praxis", "users"): {"_id", "organization_id", "email"},
    ("praxis", "organization_memberships"): {"_id", "organization_id", "role", "user_email"},
    ("praxis", "sessions"): {"session_id", "last_active", "updated_at", "agent_name", "user_info"},
    ("praxis", "agent_memories"): {"_id", "user_id", "audience"},
    ("praxis", "session_feedback"): {"_id", "session_id", "user_id", "timestamp"},
    ("praxis", "artifacts"): {"_id", "session_id"},
}
PSEUDONYMISED = {"email", "author", "user_email", "user_id"}   # fields that hold an email and are kept as a keyed hash
INTERNAL = {"restricted", "active", "keep_until", "_id"}   # _id: the database's own row id


def mode() -> str:
    m = os.environ.get("ERASURE_DESK_HELD_COPY", "full").strip().lower()
    if m not in ("full", "minimal"):
        raise ValueError("ERASURE_DESK_HELD_COPY must be 'full' or 'minimal'")
    return m


def allowed_keys(store: str, coll: str) -> set:
    return KEEP.get((store, coll), set()) | INTERNAL


def reduce(store: str, coll: str, rec: dict) -> dict:
    """The record as it is kept in minimal mode. Records of other kinds (invoices, logs) come back unchanged."""
    keep = KEEP.get((store, coll))
    if keep is None or mode() != "minimal":
        return rec
    from app.connectors.praxis_mongo import pseudonym
    out = {}
    for k, v in rec.items():
        if k in INTERNAL or k in keep:
            if k in PSEUDONYMISED and isinstance(v, str) and "@" in v:
                v = pseudonym(v)
            elif k == "user_info" and isinstance(v, dict):
                v = {"email": pseudonym(v["email"])} if v.get("email") else {}
            out[k] = v
    return out
