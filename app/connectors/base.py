"""The shape every connector follows."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field


def fingerprint(value: str) -> str:
    """Short SHA-256 of a normalised value, so we can prove a match without storing it."""
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()[:16]


@dataclass
class Finding:
    store: str          # e.g. "hubspot"
    record_type: str    # e.g. "contact", "note", "call"
    pointer: str        # where it lives, e.g. "hubspot:contact/101"
    matched_on: str     # which identifier matched: "email", "phone", "association", "text"
    value_hash: str     # fingerprint() of the matched value
    retention_class: str  # a class from app/retention_policy.py (every personal record has one; there is no "no minimum")
    summary: str        # human-readable description with NO personal values in it
    action: str = "delete"  # "delete", "redact" (person removed from a shared record) or "hold" (legal retention)
    confidence: str = "high"  # "low" = could be someone else; never deleted unless a person ticks it
    record_date: str | None = None  # when the record was created; the retention period runs from here
    hops: list = field(default_factory=list)  # how the search got here: the chain of hops (see app/jump.py)
    score: float = 1.0  # confidence 0..1 along that chain (the weakest link counts)


@dataclass
class Rec:
    """One record as the jumping search sees it: where it is, how it would be treated, and every identifier on it.
    Built by Connector.iter_records(). It carries values for matching only; they are never stored or printed."""
    store: str
    pointer: str
    record_type: str
    retention_class: str
    summary: str
    record_date: str | None = None
    action: str = "delete"                 # what to do if the record is the person's own
    own_id: str | None = None              # id other records use to point at this one, e.g. "hubspot:1032"
    links: list = field(default_factory=list)   # ids of the records this one belongs to (its parent)
    emails: list = field(default_factory=list)  # addresses the record is ABOUT (its owner)
    text_emails: list = field(default_factory=list)  # addresses merely mentioned in free text (a shared record)
    phones: list = field(default_factory=list)
    text_phones: list = field(default_factory=list)
    names: list = field(default_factory=list)
    addresses: list = field(default_factory=list)
    ids: list = field(default_factory=list)     # account ids that tie records across stores, e.g. "acct:u-mira"
    held: bool = False                     # already restricted: never a candidate, but its children still hang off it


class Connector:
    """Base class. Every connector implements discover(); erase() comes later per store."""

    name = "base"
    read_only = True   # discovery only runs connectors that are read-only during discovery
    can_erase = False  # True once erase() is implemented and reviewed for this store

    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        raise NotImplementedError

    def iter_records(self) -> list:
        """Every record in the store as a Rec, for the jumping search. Stores that cannot do this return [] and are
        searched by email only."""
        return []

    def leftover_scan(self, email: str, phone: str | None = None) -> list[str]:
        """Looks for the person ANYWHERE in the store, not just where discover() expects them.
        Returns pointers or locations of anything left. Run after erase as a second, wider check."""
        return []

    def lock(self, pointer: str, email: str, until: str) -> str:
        """Holds one record for a legal period: strips the person's identity from it, restricts access,
        records the end date. Returns 'held'. Connectors that cannot do this return 'manual_task'."""
        return "manual_task"

    def can_lock(self, pointer: str) -> bool:
        """True if lock() really restricts this record in the store. False: the record can only be kept as it is until
        its date (the desk still tracks it in the holds table and the timer deletes it then)."""
        return True

    def peek(self, pointer: str, fields: list[str]) -> dict:
        """Vault read of one held record: returns ONLY the named fields. Default: not supported (a person must look by hand)."""
        raise NotImplementedError

    def erase(self, pointer: str, action: str, email: str, phone: str | None) -> str:
        """Acts on one record. Returns 'deleted', 'redacted' or 'not_found'."""
        raise NotImplementedError
