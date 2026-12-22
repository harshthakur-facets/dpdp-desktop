"""HubSpot connector for a real HubSpot account (aimed first at a developer TEST account / sandbox).

Built against HubSpot's documented CRM API (v3 objects, v4 associations, account-info). Nothing here is verified against a live
account yet: it is tested with a faked HubSpot (httpx MockTransport) and must be tried on the sandbox before anything else.

Safety rules in this file:
  * The token is read from HUBSPOT_ACCESS_TOKEN at the moment of each call. It is never stored on the object, printed, logged or put in an error.
  * Discovery is read-only: only GET and the read-only search / batch-read POSTs.
  * Anything that changes data (lock, redact, delete) is blocked unless BOTH are set:
        ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1
        ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID=<the sandbox's hub id>
    and the account the token belongs to really has that id (checked with GET /account-info/v3/details before the first write).
    A production token therefore cannot change anything, even if the switch is set by mistake.
  * Searches are limited by HubSpot to 5 requests a second per account, so calls are spaced and 429 answers are retried.

Open points (see the design doc): HubSpot cannot truly "seal" a record, so lock() only opts a contact out of email and tags it
(needs two custom contact properties, created on the first lock() by ensure_hold_properties()); archived (deleted) calls and
notes stay recoverable in HubSpot's recycling bin for a while. With ERASURE_DESK_HELD_COPY=minimal, lock() also cuts held
records down to the whitelist in app/minimise.py (checked against the dummy HubSpot only).

Run end to end against the local dummy HubSpot (testbed/hubspot_dummy, python -m testbed.hubspot_e2e) on 21 Dec 2026.
That run found and fixed: owner tasks quoting the address were missed; secondary emails were not searched; the first
lock() failed because the custom properties did not exist yet; summaries listed HubSpot's system fields.
"""

from __future__ import annotations

import os
import re
import time
from typing import Optional

import httpx

from app.connectors.base import Connector, Finding, fingerprint, email_hint
from app import settings
from app.matching import _EMAIL_IN_TEXT, email_relation, extract_emails, mentions, redact_text, normalise, words

BASE_URL = "https://api.hubapi.com"
CONTACT_PROPS = ["email", "hs_additional_emails", "phone", "mobilephone", "firstname", "lastname", "jobtitle", "company",
                 "lastmodifieddate", "erasure_desk_hold"]
# HubSpot adds these to every answer; they say nothing about the person
SYSTEM_PROPS = {"lastmodifieddate", "erasure_desk_hold", "hs_object_id", "createdate", "hs_lastmodifieddate"}
# Free-text records that can quote the person while belonging to someone else (Outrider writes a prospect's reply into a
# company note and an owner task). Searched by text; the person is cut out of them, the record stays.
ORPHANED_BY_GDPR_DELETE = ("calls", "tasks")
TEXT_FIELDS = {"note": ["hs_note_body"], "task": ["hs_task_body", "hs_task_subject"],
               "call": ["hs_call_body", "hs_call_title"],
               "meeting": ["hs_meeting_body", "hs_meeting_title", "hs_internal_meeting_notes"],
               "email": ["hs_email_text", "hs_email_subject"]}
# The fields HubSpot lets us FILTER on. Email bodies cannot be searched through the API (CONTAINS_TOKEN on hs_email_text or
# hs_email_html answers 400, seen on a real account): only the subject can. Emails linked to the person's contact are still
# found through the association; the plan says plainly that unlinked email bodies are out of reach.
SEARCH_FIELDS = {**TEXT_FIELDS, "email": ["hs_email_subject"]}
EMAIL_BODY_NOTE = ("the bodies of emails that are not linked to the person's contact cannot be searched through HubSpot's API "
                   "(only subjects can). Emails linked to the person are still found. Check HubSpot's own email search by hand.")
# activity type (URL name) -> pointer name
# Used for a vault copy only when HubSpot refuses to list a type's properties (no schema-read scope for it).
STANDARD_PROPS = {
    "calls": ["hs_timestamp", "hs_call_title", "hs_call_body", "hs_call_direction", "hs_call_duration", "hs_call_status"],
    "notes": ["hs_timestamp", "hs_note_body", "hs_attachment_ids"],
    "emails": ["hs_timestamp", "hs_email_subject", "hs_email_text", "hs_email_direction", "hs_email_status"],
    "meetings": ["hs_timestamp", "hs_meeting_title", "hs_meeting_body", "hs_meeting_start_time", "hs_meeting_end_time"],
    "tasks": ["hs_timestamp", "hs_task_subject", "hs_task_body", "hs_task_status", "hs_task_priority"],
    "contacts": ["createdate", "lastmodifieddate", "lifecyclestage", "hs_lead_status", "notes_last_updated"],
}
ACTIVITIES = {"calls": "call", "notes": "note", "emails": "email", "meetings": "meeting", "tasks": "task"}
PLURAL = {v: k for k, v in ACTIVITIES.items()}
MAX_RETRIES = 5
BATCH = 100   # HubSpot batch archive / read / update take at most 100 ids a call
# Minimal held copies (ERASURE_DESK_HELD_COPY=minimal, see app/minimise.py): the HubSpot names of the fields minimise.KEEP
# keeps. "id" is the record id and "contact_id" the association, both kept anyway; "last_activity" is HubSpot's own
# read-only lastmodifieddate. The email is kept only as a keyed hash, in a custom property, because HubSpot's email
# property accepts only a real address.
LIVE_NAME = {"date": "hs_timestamp", "email": "erasure_desk_email_hash"}   # hs_email_optout is read-only: HubSpot keeps it
# hs_email_optout cannot be written (HubSpot answers "read only property"). The opt-out goes through the communication
# preferences API when ERASURE_DESK_HUBSPOT_OPTOUT=api (needs the communication_preferences.write scope); otherwise each
# held contact opens a tracked manual task on the request ("opt the person out of all email").
OPTOUT_TASK = "hubspot_optout"
# Real HubSpot search can lag a write by a few seconds. Before the desk's re-check, the connector waits this long once.
SEARCH_SETTLE_SECONDS = 5.0
HOLD_PROPS = {"erasure_desk_hold", "erasure_desk_hold_until", "erasure_desk_email_hash"}


_AT = r"\s*(?:@|[\[(<{]\s*at\s*[\])>}]|\bat\b)\s*"
_DOT = r"(?:\.|\s*[\[(<{]\s*dot\s*[\])>}]\s*|\s+dot\s+)"


def _obfuscated_pattern(email: str):
    """priya.nair@example.com written as 'priya.nair at example dot com', 'priya [dot] nair (at) example [dot] com'.
    Needs at least one word-spelled part (an 'at' or a 'dot'): a plain address is the exact case."""
    local, _, domain = normalise(email).partition("@")
    part = lambda x: _DOT.join(re.escape(t) for t in x.split("."))  # noqa: E731
    return re.compile(r"(?<![\w.+-])" + part(local) + _AT + part(domain) + r"(?![\w-]|\.\w)", re.I)


def obfuscated_in(text: str, email: str) -> bool:
    plain = normalise(email)
    return any(m.group(0).lower() != plain for m in _obfuscated_pattern(email).finditer(text or ""))


def text_relation(text: str, email: str) -> Optional[str]:
    """How an address in free text relates to the requester's: 'exact' (the whole address, nothing longer around it),
    'variant' (the same mailbox with a +tag, or a Gmail dot form), 'spelled' (written out as 'x at y dot com'): both
    probably the same person, a human decides. Otherwise None."""
    if mentions(text, email):
        return "exact"
    if any(email_relation(t, email) for t in extract_emails(text)):
        return "variant"
    if obfuscated_in(text, email):
        return "spelled"   # 'priya.nair at example dot com'
    return None


def redact_variants(text: str, email: str) -> str:
    """Cuts every +tag or Gmail-dot form of the address, and every spelled-out form ('x at y dot com'), out of the text.
    Whole addresses only."""
    text = _EMAIL_IN_TEXT.sub(lambda m: "[redacted]" if email_relation(m.group(0), email) else m.group(0), text or "")
    return _obfuscated_pattern(email).sub("[redacted]", text)


def redact_address(text: str, email: str) -> str:
    """The address itself wherever it stands alone; the tagged forms only when the exact address is NOT in the text, so a
    record found through a tagged form (and ticked by a person) really loses it, and a record that has the exact address
    keeps any other mailbox variant a human has not looked at."""
    if mentions(text, email):
        return redact_text(text, email, None)
    return redact_variants(text, email)


class HubSpotError(Exception):
    """A HubSpot call failed. The message never contains the token or any record values."""


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]  # HubSpot searches phones without the country code


class HubSpotLiveConnector(Connector):
    name = "hubspot"
    read_only = True  # discover() and leftover_scan() never write

    def __init__(self, client: Optional[httpx.Client] = None, sleep=time.sleep, min_interval: float = 0.25):
        self._client = client
        self._sleep = sleep
        self._min_interval = min_interval  # 5 searches a second is HubSpot's limit
        self._last = 0.0
        self._write_checked = False
        self._props_ready = False
        self._followups: list[str] = []
        self._wrote = False
        self.search_gaps: list[str] = []   # parts that could not be read in the searches so far (read by discovery)
        self.search_notes: list[str] = []  # things the plan should say about the search that are not failures
        self._adopted_phone: dict[str, str] = {}   # requester email -> the number found on their own contact

    def mode_label(self) -> dict:
        """For the pages: this is the real HubSpot API, and changes reach only the one account named for them."""
        portal = os.environ.get("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "").strip()
        base = os.environ.get("HUBSPOT_BASE_URL", "")
        if base.startswith("http://127.0.0.1") or base.startswith("http://localhost"):
            return {"live": False, "label": "dummy HubSpot (local model)",
                    "erase": "can change the local dummy only" if self.can_erase else "read-only"}
        if self.can_erase and portal:
            return {"live": True, "label": f"LIVE HubSpot, test account {portal}",
                    "erase": f"can search, hold and delete in test account {portal} only"}
        return {"live": True, "label": "LIVE HubSpot, read-only", "erase": "read-only: changes are switched off"}

    def __repr__(self) -> str:  # never show anything configurable
        return "HubSpotLiveConnector()"

    # --- plumbing ---------------------------------------------------------------
    @property
    def can_erase(self) -> bool:
        return os.environ.get("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES") == "1"

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(base_url=os.environ.get("HUBSPOT_BASE_URL", BASE_URL), timeout=20)
        return self._client

    def _token(self) -> str:
        t = os.environ.get("HUBSPOT_ACCESS_TOKEN", "").strip()
        if not t:
            raise HubSpotError("HUBSPOT_ACCESS_TOKEN is not set")
        return t

    def _request(self, method: str, path: str, json=None, params=None, allow_404: bool = False):
        if method != "GET" and not path.endswith(("/search", "/batch/read")):
            self._wrote = True
        for attempt in range(MAX_RETRIES + 1):
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                self._sleep(wait)
            self._last = time.monotonic()
            try:
                r = self._http().request(method, path, json=json, params=params,
                                         headers={"Authorization": f"Bearer {self._token()}"})
            except httpx.HTTPError as e:
                raise HubSpotError(f"could not reach HubSpot ({type(e).__name__})") from None
            if r.status_code == 429 or r.status_code >= 500:
                if attempt < MAX_RETRIES:
                    # HubSpot's 429s rarely carry Retry-After: back off 1, 2, 4, 8, 10 s (its burst window is 10 s)
                    try:
                        delay = min(float(r.headers["Retry-After"]), 10.0)
                    except (KeyError, ValueError):
                        delay = min(2.0 ** attempt, 10.0)
                    self._sleep(delay)
                    continue
            if r.status_code == 404 and allow_404:
                return None
            if r.status_code in (401, 403):
                raise HubSpotError(f"HubSpot refused the token for {method} {path.split('?')[0]} ({r.status_code}): check its scopes")
            if r.status_code >= 400:
                try:
                    msg = str(r.json().get("message", ""))[:200]
                except Exception:
                    msg = ""
                raise HubSpotError(f"HubSpot returned {r.status_code} for {method} {path.split('?')[0]}: {msg}")
            return r.json() if r.content else {}
        raise HubSpotError(f"HubSpot kept answering {r.status_code}; gave up on {method} {path.split('?')[0]}")

    @staticmethod
    def _mask(msg: str) -> str:
        """HubSpot's own message for a rejected search, with any address taken out, for the plan."""
        return re.sub(r"[\w.+-]+@[\w.-]+", "<address>", msg or "")[:160]

    def _search_groups(self, object_type: str, groups: list, props: list, optional: bool = False, what: str = "") -> list:
        """HubSpot allows 5 filter groups a search. Asks in chunks of 5, merges by id, and keeps only records that still
        exist (HubSpot's search index shows deleted records for many minutes: each hit is read back before it is listed).
        If HubSpot answers 400 to a chunk, each group is tried alone so one bad filter does not blank the rest. A group
        HubSpot refuses is reported, never silently dropped: as a plan note when it only widens the search (optional), as
        a gap that needs acknowledging when it is part of the core search."""
        seen: dict = {}
        rejected: list[str] = []
        for i in range(0, len(groups), 5):
            chunk = groups[i:i + 5]
            try:
                rows = self._search(object_type, chunk, props)
            except HubSpotError as e:
                if "returned 400" not in str(e):
                    raise   # a scope, rate limit or outage: the caller reports it
                rows = []
                for g in chunk:
                    try:
                        rows += self._search(object_type, [g], props)
                    except HubSpotError as e2:
                        if "returned 400" not in str(e2):
                            raise
                        f = (g.get("filters") or [{}])[0]
                        rejected.append(f"{f.get('propertyName', '?')} {f.get('operator', '')}: {self._mask(str(e2).split(': ', 1)[-1])}")
            for r in rows:
                seen.setdefault(str(r["id"]), r)
        if rejected:
            label = what or object_type
            msg = f"HubSpot refused part of the {label} search ({'; '.join(sorted(set(rejected)))[:300]})"
            if optional:
                self._note(msg + ": the weaker matches it would find are not listed")
            else:
                if msg + ", not searched" not in self.search_gaps:
                    self.search_gaps.append(msg + ", not searched")
        live = self._batch_read(object_type, list(seen), ["hs_object_id"]) if seen else {}
        return [r for i, r in seen.items() if i in live]

    def _search(self, object_type: str, groups: list, props: list, limit: int = 100) -> list:
        out, after = [], None
        while True:
            body = {"filterGroups": groups, "properties": props, "limit": limit}
            if after:
                body["after"] = after
            data = self._request("POST", f"/crm/v3/objects/{object_type}/search", json=body)
            out.extend(data.get("results", []))
            after = ((data.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                return out

    def _associated_ids(self, contact_id: str, assoc_type: str) -> list[str]:
        return self._associated_ids_of("contacts", contact_id, assoc_type)

    def _associated_ids_of(self, from_type: str, from_id: str, assoc_type: str) -> list[str]:
        ids, after = [], None
        while True:
            params = {"limit": 500, **({"after": after} if after else {})}
            data = self._request("GET", f"/crm/v4/objects/{from_type}/{from_id}/associations/{assoc_type}",
                                 params=params, allow_404=True) or {}
            ids.extend(str(r["toObjectId"]) for r in data.get("results", []))
            after = ((data.get("paging") or {}).get("next") or {}).get("after")
            if not after:
                return ids

    def _batch_read(self, object_type: str, ids: list[str], props: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for i in range(0, len(ids), 100):
            data = self._request("POST", f"/crm/v3/objects/{object_type}/batch/read", allow_404=True,
                                 json={"properties": props, "inputs": [{"id": x} for x in ids[i:i + 100]]}) or {}
            for r in data.get("results", []):
                out[str(r["id"])] = r.get("properties", {})
        return out

    @staticmethod
    def _plus_forms(email: str) -> tuple[str, str]:
        """(the mailbox without a +tag, the wildcard that finds its tagged forms): priya@x.com -> priya+*@x.com."""
        local, _, domain = normalise(email).partition("@")
        base = local.split("+")[0]
        return f"{base}@{domain}", f"{base}+*@{domain}"

    def _contacts(self, email: str, phone_digits: str) -> list:
        base, wild = self._plus_forms(email)
        core = [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email}]},
                {"filters": [{"propertyName": "hs_additional_emails", "operator": "CONTAINS_TOKEN", "value": email}]}]
        if phone_digits:
            core.append({"filters": [{"propertyName": "hs_searchable_calculated_phone_number",
                                      "operator": "CONTAINS_TOKEN", "value": phone_digits}]})
        # the same mailbox with a +tag (or without one, if the request itself is tagged): possible matches only
        wide = [{"filters": [{"propertyName": "email", "operator": "EQ", "value": base}]},
                {"filters": [{"propertyName": "email", "operator": "CONTAINS_TOKEN", "value": wild}]},
                {"filters": [{"propertyName": "hs_additional_emails", "operator": "CONTAINS_TOKEN", "value": wild}]}]
        seen = {str(r["id"]): r for r in self._search_groups("contacts", core, CONTACT_PROPS, what="contacts")}
        for r in self._search_groups("contacts", wide, CONTACT_PROPS, optional=True, what="contacts (+tag forms)"):
            seen.setdefault(str(r["id"]), r)
        rows = list(seen.values())
        # HubSpot's wildcard is loose: keep only what is really this mailbox, a +tag form of it, or a phone match
        out = []
        for c in rows:
            p = c.get("properties", {})
            if any(email_relation(a, email) for a in self._emails_of(p)):
                out.append(c)
            elif phone_digits and phone_digits in _digits(" ".join(filter(None, [p.get("phone"), p.get("mobilephone")]))):
                out.append(c)
        return out

    def _mentions(self, email: str, with_variants: bool = False) -> list[tuple[str, dict]]:
        """Notes, tasks, calls, meetings and emails whose text quotes the address, as (kind, record). Best effort: HubSpot tokenises text, so an
        address in free text may not always match; each hit is confirmed against the text itself. With variants, a
        +tag form of the mailbox is returned too, as (kind, record) with record["_relation"] = "variant"."""
        out = []
        base, wild = self._plus_forms(email)
        for kind, fields in SEARCH_FIELDS.items():
            # HubSpot does not say how it splits text into tokens. Ask both ways: the whole address as one token, and
            # every piece of it (asha AND rao AND example AND com) in the same field. Each hit is then confirmed below.
            pieces = [x for x in re.split(r"[^a-z0-9]+", email) if x][:6]
            groups, wide = [], []
            for f in fields:
                groups.append({"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": email}]})
                if len(pieces) > 1:
                    groups.append({"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": x} for x in pieces]})
                if with_variants:   # +tag forms: only widen the search, so a refusal is a note, not a gap
                    wide.append({"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": wild}]})
                    if base != email:
                        wide.append({"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": base}]})
            try:
                found = {str(r["id"]): r for r in self._search_groups(PLURAL[kind], groups, fields + ["hs_timestamp"],
                                                                      what=f"{PLURAL[kind]} text")}
                if wide:
                    for r in self._search_groups(PLURAL[kind], wide, fields + ["hs_timestamp"], optional=True,
                                                 what=f"{PLURAL[kind]} text (+tag forms)"):
                        found.setdefault(str(r["id"]), r)
                rows = list(found.values())
            except HubSpotError as e:
                self._gap(f"{PLURAL[kind]} text", e)
                continue
            for r in rows:
                text = " ".join((r.get("properties", {}).get(f) or "") for f in fields)
                rel = text_relation(text, email)   # whole address only: ...@example.com.au is not ...@example.com
                if rel == "exact" or (rel in ("variant", "spelled") and with_variants):
                    out.append((kind, {**r, "_relation": rel}))
        return out

    @staticmethod
    def _phone_token_groups(d: str) -> list[list[str]]:
        """The ways a 10-digit number is usually split in text, as lists of tokens that must ALL be in the field."""
        # tokens that must ALL be in the field. HubSpot does not publish how it splits numbers, so ask for the digits,
        # the usual spaced splits, and the usual one-word writings with a hyphen or dot (with and without a leading 0)
        return [[d], ["0" + d], [d[:5], d[5:]], [d[:3], d[3:6], d[6:]], [d[:4], d[4:7], d[7:]],
                [d[:5] + "-" + d[5:]], ["0" + d[:5] + "-" + d[5:]], [d[:5] + "." + d[5:]],
                [d[:3] + "-" + d[3:6] + "-" + d[6:]], [d[:3] + "." + d[3:6] + "." + d[6:]]]

    def _phone_mentions(self, digits: str) -> list[tuple[str, dict]]:
        """Notes, tasks, calls, meetings and emails whose text holds the phone number in any common writing. Confirmed
        against the text with the number-aware pattern, so +91 98000 00222 and 098000-00222 are the same number."""
        out = []
        for kind, fields in SEARCH_FIELDS.items():
            if kind == "email":
                continue   # subjects do not hold numbers, and bodies cannot be searched
            groups = [{"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": t} for t in toks]}
                      for f in fields[:1] for toks in self._phone_token_groups(digits)]   # the body; titles rarely hold numbers
            try:
                rows = self._search_groups(PLURAL[kind], groups, fields + ["hs_timestamp"], optional=True,
                                           what=f"{PLURAL[kind]} text (phone number)")
            except HubSpotError as e:
                self._gap(f"{PLURAL[kind]} text (phone)", e)
                continue
            for r in rows:
                text = " ".join((r.get("properties", {}).get(f) or "") for f in fields)
                if mentions(text, None, digits):
                    out.append((kind, r))
        return out

    NAME_LIMIT = 25   # name-only candidates listed per request: a common name would otherwise bury the plan

    def _name_mentions(self, first: str, last: str) -> list[tuple[str, dict]]:
        """Notes that name the person (first and last name) but hold no email address and are not attached to anyone
        else's contact. The weakest kind of match: always a weak match."""
        first, last = first.strip(), last.strip()
        if len(first) < 2 or len(last) < 2:
            return []
        fields = TEXT_FIELDS["note"]
        groups = [{"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": w.casefold()} for w in (first, last)]}
                  for f in fields]
        try:
            rows = self._search_groups("notes", groups, fields + ["hs_timestamp"], optional=True, what="notes text (name)")
        except HubSpotError as e:
            self._gap("notes text (name)", e)
            return []
        out, skipped = [], 0
        for r in rows:
            text = " ".join((r.get("properties", {}).get(f) or "") for f in fields)
            have = set(words(text))
            if not ({w for w in words(first)} <= have and {w for w in words(last)} <= have):
                continue
            plain = re.sub(r"<[^>]+>", " ", text)
            if _EMAIL_IN_TEXT.search(plain) or re.search(r"\bat\b[^.]{0,40}?\bdot\b|\[at\]|\(at\)", plain, re.I):
                continue   # it carries an address: if it were the person's it was found by address; else it is someone else's
            if len(out) >= self.NAME_LIMIT:
                skipped += 1
                continue
            if set(self._associated_ids_of("notes", str(r["id"]), "contacts")):
                continue   # attached to a contact: someone else's, or the person's own (found through the association)
            out.append(("note", r))
        if skipped:
            self._note(f"{skipped} more notes name the person than the {self.NAME_LIMIT} listed (a common name?): not shown")
        return out

    def _note(self, msg: str) -> None:
        """Something the plan should say about this search that is not a failure (for example the recycling bin)."""
        if msg not in self.search_notes:
            self.search_notes.append(msg)

    def _gap(self, what: str, e: Exception) -> None:
        """A part of HubSpot that could not be read. It is NOT treated as empty: the plan says it was not searched."""
        code = re.search(r"\((\d{3})\)|returned (\d{3})", str(e))
        status = (code.group(1) or code.group(2)) if code else "error"
        msg = f"HubSpot {what} could not be read ({status}{': missing scope' if status in ('401', '403') else ''}), not searched"
        if msg not in self.search_gaps:
            self.search_gaps.append(msg)

    @staticmethod
    def _emails_of(p: dict) -> list[str]:
        extra = re.split(r"[;,\s]+", p.get("hs_additional_emails") or "")
        return [e.strip().lower() for e in [p.get("email") or "", *extra] if e.strip()]

    # --- discovery (read-only) -------------------------------------------------
    def discover(self, email: str, phone: Optional[str] = None) -> list[Finding]:
        email_n = email.strip().lower()
        phone_n = _digits(phone) if phone else ""
        findings: list[Finding] = []
        contact_ids: list[str] = []
        low: set[str] = set()
        contacts_found = self._contacts(email_n, phone_n)   # contacts are the core: if they cannot be read, the search fails
        for c in contacts_found:
            cid, p = str(c["id"]), c.get("properties", {})
            by_email = email_n in self._emails_of(p)
            by_secondary = by_email and (p.get("email") or "").lower() != email_n
            by_variant = (not by_email) and any(email_relation(a, email_n) for a in self._emails_of(p))
            contact_ids.append(cid)
            if not by_email:
                low.add(cid)  # a +tag form of the mailbox, or a phone match only: might be someone else
            phone_n = phone_n or _digits(p.get("phone") or p.get("mobilephone") or "")
            if p.get("erasure_desk_hold") == "true":
                continue  # already held for its legal period; it still owns its calls and notes below
            filled = sorted(k for k, v in p.items() if v and k not in SYSTEM_PROPS)
            findings.append(Finding(
                store=self.name, record_type="contact", pointer=f"hubspot:contact/{cid}",
                matched_on=("secondary_email" if by_secondary else "email") if by_email
                else "email_variant" if by_variant else "phone",
                value_hash=fingerprint(email_n if by_email or by_variant else phone_n), retention_class="personal_data",
                summary=("A +tag form of the same mailbox (weak match, check it is theirs): " if by_variant else "") + f"Contact record with {len(filled)} filled fields ({', '.join(filled)})",
                confidence="low" if cid in low else "high", record_date=p.get("lastmodifieddate")))
        # The number to look for in free text: the one given, else the one on a contact that holds the person's own address.
        text_phone = _digits(phone) if phone else ""
        first = last = ""
        phone_holders: set[str] = set()
        for c in contacts_found:
            p = c.get("properties", {})
            if email_n in self._emails_of(p):
                text_phone = text_phone or _digits(p.get("phone") or p.get("mobilephone") or "")
                first = first or (p.get("firstname") or "")
                last = last or (p.get("lastname") or "")
        if text_phone:
            self._adopted_phone[email_n] = text_phone
            try:   # how many contacts hold this number: a switchboard says nothing about one person
                for c in self._search("contacts", [{"filters": [{"propertyName": "hs_searchable_calculated_phone_number",
                                                                  "operator": "CONTAINS_TOKEN", "value": text_phone}]}],
                                      ["phone", "mobilephone"]):
                    phone_holders.add(str(c["id"]))
            except HubSpotError as e:
                self._gap("contacts by phone", e)
        linked: set[str] = set()
        for cid in contact_ids:
            for assoc, singular in ACTIVITIES.items():
                try:   # one unreadable type (e.g. emails without their scope) must not blank the whole search
                    ids = [i for i in self._associated_ids(cid, assoc) if f"{singular}/{i}" not in linked]
                    props = self._batch_read(assoc, ids, ["hs_timestamp"]) if ids else {}
                except HubSpotError as e:
                    self._gap(f"{assoc} linked to contacts", e)
                    continue
                if not ids:
                    continue
                for i in ids:
                    if i not in props:
                        continue  # association to a record that no longer exists
                    linked.add(f"{singular}/{i}")
                    findings.append(Finding(
                        store=self.name, record_type=singular, pointer=f"hubspot:{singular}/{i}", matched_on="association",
                        value_hash=fingerprint(email_n), retention_class="personal_data",
                        summary=f"{singular.title()} linked to the contact",
                        confidence="low" if cid in low else "high", record_date=props[i].get("hs_timestamp")))
        for kind, n in self._mentions(email_n, with_variants=True):
            if f"{kind}/{n['id']}" in linked:
                continue
            variant = n["_relation"] in ("variant", "spelled")
            what = ("a +tag form of the person's address" if n["_relation"] == "variant"
                    else "the person's address spelled out (at / dot)")
            findings.append(Finding(
                store=self.name, record_type=kind, pointer=f"hubspot:{kind}/{n['id']}",
                matched_on="text_variant" if variant else "text",
                value_hash=fingerprint(email_n), retention_class="personal_data",
                summary=(f"{kind.title()} that mentions {what} (weak match, check it is theirs)"
                         if variant else f"{kind.title()} that mentions the person in its text"),
                action="redact", confidence="low" if variant else "high",
                record_date=n.get("properties", {}).get("hs_timestamp")))
        seen = {f.pointer for f in findings}
        if text_phone:
            if len(phone_holders) > settings.get("max_people"):
                self._note(f"the phone number is on {len(phone_holders)} contacts (a switchboard?), so free text was not "
                           "searched for it")
            else:
                for kind, n in self._phone_mentions(text_phone):
                    ptr = f"hubspot:{kind}/{n['id']}"
                    if ptr in seen or f"{kind}/{n['id']}" in linked:
                        continue
                    seen.add(ptr)
                    findings.append(Finding(
                        store=self.name, record_type=kind, pointer=ptr, matched_on="phone_text",
                        value_hash=fingerprint(text_phone), retention_class="personal_data",
                        summary=f"{kind.title()} that holds the person's phone number but not their address (possible match, "
                                "not ticked: the number may belong to someone else)",
                        action="redact", confidence="low", record_date=n.get("properties", {}).get("hs_timestamp")))
        for kind, n in (self._name_mentions(first, last) if first and last else []):
            ptr = f"hubspot:{kind}/{n['id']}"
            if ptr in seen:
                continue
            seen.add(ptr)
            findings.append(Finding(
                store=self.name, record_type=kind, pointer=ptr, matched_on="name_text",
                value_hash=fingerprint(email_n), retention_class="personal_data",
                summary="Note that names the person but holds no address or number (weak match, check it is theirs: another "
                        "person may share the name; edit by hand if it is them)",
                action="redact", confidence="low", record_date=n.get("properties", {}).get("hs_timestamp")))
        self._note(EMAIL_BODY_NOTE[0].upper() + EMAIL_BODY_NOTE[1:])
        self._note("HubSpot's recycling bin was not searched: its search cannot see archived records, so a contact or "
                   "activity deleted within the last 90 days may still be restorable there. Check it by hand.")
        return findings

    def discover_weak(self, names: list, phone: Optional[str] = None) -> list[Finding]:
        """A search started from a name or a phone number instead of an email. Every result is a POSSIBLE match, never
        ticked: another person can share a name or a number. A contact found this way brings its own records (found by
        its email, as an email search would), all marked possible."""
        from app.jump import fold_name
        hits: dict[str, tuple[dict, str]] = {}
        for n in names:
            ws = n.split()
            if len(ws) < 2:
                continue
            want = sorted(fold_name(n))
            for first, last in {(ws[0], " ".join(ws[1:])), (ws[-1], " ".join(ws[:-1]))}:
                group = [{"filters": [{"propertyName": "firstname", "operator": "EQ", "value": first},
                                      {"propertyName": "lastname", "operator": "EQ", "value": last}]}]
                for r in self._search_groups("contacts", group, CONTACT_PROPS, optional=True, what="contacts by name"):
                    p = r.get("properties", {})
                    if sorted(fold_name(f"{p.get('firstname') or ''} {p.get('lastname') or ''}")) == want:
                        hits.setdefault(str(r["id"]), (r, "name"))
        digits = _digits(phone) if phone else ""
        if digits:
            try:
                rows = self._search("contacts", [{"filters": [{"propertyName": "hs_searchable_calculated_phone_number",
                                                               "operator": "CONTAINS_TOKEN", "value": digits}]}], CONTACT_PROPS)
            except HubSpotError as e:
                self._gap("contacts by phone", e)
                rows = []
            if len(rows) > settings.get("max_people"):
                self._note(f"the phone number is on {len(rows)} contacts (a switchboard?), so it was not followed")
            else:
                for r in rows:
                    hits.setdefault(str(r["id"]), (r, "phone"))
        out: dict[str, Finding] = {}
        # One contact matches: bring their calls, notes and so on too. Several: list the contacts only (following each
        # one is slow and buries the plan), and say how to see the rest.
        follow = len(hits) == 1
        if len(hits) > 1:
            self._note(f"{len(hits)} HubSpot contacts match: only the contacts are listed. Search by the right one's email "
                       "to include their calls, notes and other records")
        for cid, (r, via) in list(hits.items())[:self.NAME_LIMIT]:
            p = r.get("properties", {})
            own = (p.get("email") or "").strip().lower()
            found = self.discover(own) if own and follow else []
            if not any(f.pointer == f"hubspot:contact/{cid}" for f in found):
                filled = sorted(k for k, v in p.items() if v and k not in SYSTEM_PROPS)
                found.insert(0, Finding(store=self.name, record_type="contact", pointer=f"hubspot:contact/{cid}",
                                        matched_on=via, value_hash=fingerprint(digits or cid), retention_class="personal_data",
                                        summary=f"Contact record with {len(filled)} filled fields", action="delete",
                                        record_date=p.get("lastmodifieddate")))
            for f in found:
                f.confidence = "low"
                if f.pointer == f"hubspot:contact/{cid}":
                    f.matched_on, f.hint = via, email_hint(own)
                f.summary += f" (found by {via}: weak match, check it is theirs)"
                out.setdefault(f.pointer, f)
        if digits and len(hits) <= settings.get("max_people"):
            for kind, n in self._phone_mentions(digits):
                ptr = f"hubspot:{kind}/{n['id']}"
                out.setdefault(ptr, Finding(store=self.name, record_type=kind, pointer=ptr, matched_on="phone_text",
                                            value_hash=fingerprint(digits), retention_class="personal_data",
                                            summary=f"{kind.title()} that holds the phone number (weak match, check it is theirs)",
                                            action="redact", confidence="low",
                                            record_date=n.get("properties", {}).get("hs_timestamp")))
        for n in names:
            ws = n.split()
            for kind, r in (self._name_mentions(ws[0], " ".join(ws[1:])) if len(ws) >= 2 else []):
                ptr = f"hubspot:{kind}/{r['id']}"
                out.setdefault(ptr, Finding(store=self.name, record_type=kind, pointer=ptr, matched_on="name_text",
                                            value_hash=fingerprint(n.lower()), retention_class="personal_data",
                                            summary="Note that names the person but holds no address or number (possible "
                                                    "match, not ticked)", action="redact", confidence="low",
                                            record_date=r.get("properties", {}).get("hs_timestamp")))
        return list(out.values())

    def view(self, pointer: str):
        kind, rid = self._split(pointer)
        otype = "contacts" if kind == "contact" else PLURAL[kind]
        props = self._batch_read(otype, [rid], self._all_props(otype)).get(str(rid))
        return None if props is None else {k: v for k, v in props.items() if v not in (None, "")}

    def web_link(self, pointer: str):
        """Contacts have their own page. Calls, notes, emails and so on are shown on their contact's page. Only for the
        real HubSpot (not the local dummy), in the account the desk is pointed at."""
        portal = os.environ.get("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "").strip()
        base = os.environ.get("HUBSPOT_BASE_URL", "")
        kind, rid = self._split(pointer)
        if kind != "contact" or not portal or not rid.isdigit() or base.startswith(("http://127.0.0.1", "http://localhost")):
            return None
        return f"https://app.hubspot.com/contacts/{portal}/record/0-1/{rid}"

    def detail_candidates(self, details: list) -> list:
        """Contacts (and records named by ID) that may hold the details; app/details.py decides which really do.
        Secret-looking values are never sent to HubSpot's search."""
        from app.details import FIELDS, norm_key
        groups, ids, texts = [], [], []
        wanted = set(CONTACT_PROPS) | {"linkedin", "hs_linkedin_url", "city", "state", "country", "jobtitle", "company"}
        known = set(self._all_props("contacts"))
        for d in details:
            key, value = d["key"], d.get("value")
            if d.get("secret") or not value:
                self._note("a secret-looking value was not sent to HubSpot's search (it is matched in the other stores only)")
                continue
            if key in ("id", "hubspotid", "contactid", "ticketid", "") and value.isdigit():
                ids.append(value)
            if key in ("company", "title", "city"):
                for f in FIELDS[key]:
                    if f in known:
                        groups.append({"filters": [{"propertyName": f, "operator": "EQ", "value": value}]})
            elif key == "url":
                for f in FIELDS["url"]:
                    if f in known:
                        groups.append({"filters": [{"propertyName": f, "operator": "EQ", "value": value}]})
                        wanted.add(f)
            elif key == "name":
                ws = value.split()
                if len(ws) >= 2:
                    groups.append({"filters": [{"propertyName": "firstname", "operator": "EQ", "value": ws[0]},
                                               {"propertyName": "lastname", "operator": "EQ", "value": " ".join(ws[1:])}]})
            elif key == "phone":
                digits = _digits(value)
                if digits:
                    groups.append({"filters": [{"propertyName": "hs_searchable_calculated_phone_number",
                                                "operator": "CONTAINS_TOKEN", "value": digits}]})
            else:
                prop = next((p for p in known if norm_key(p) == key), None) if key else None
                if prop:
                    groups.append({"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]})
                    wanted.add(prop)
                elif not key:
                    texts.append(value)
        wanted = sorted(wanted & known | set(CONTACT_PROPS))
        rows: dict = {}
        try:
            if groups:
                for r in self._search_groups("contacts", groups, wanted, optional=True, what="contacts by detail"):
                    rows[("contacts", str(r["id"]))] = r.get("properties", {})
            for value in texts:   # HubSpot's own text search over a contact's main fields
                data = self._request("POST", "/crm/v3/objects/contacts/search",
                                     json={"query": value, "properties": wanted, "limit": 50}) or {}
                for r in data.get("results", []):
                    rows[("contacts", str(r["id"]))] = r.get("properties", {})
            for otype in (["contacts"] + list(ACTIVITIES)) if ids else []:
                for rid, props in self._batch_read(otype, ids, self._all_props(otype)).items():
                    rows[(otype, rid)] = props
        except HubSpotError as e:
            self._gap("records by detail", e)
        out = []
        for (otype, rid), props in rows.items():
            if props.get("erasure_desk_hold") == "true":
                continue
            kind = "contact" if otype == "contacts" else ACTIVITIES[otype]
            owner = (props.get("email") or "").strip().lower()
            if otype != "contacts":
                linked = self._associated_ids_of(otype, rid, "contacts")
                if len(linked) == 1:
                    c = self._batch_read("contacts", linked, ["email"]).get(str(linked[0])) or {}
                    owner = (c.get("email") or "").strip().lower()
            out.append({"pointer": f"hubspot:{kind}/{rid}", "fields": {**props, "id": rid}, "owner": owner,
                        "record_type": kind, "retention": "personal_data", "action": "delete",
                        "date": props.get("lastmodifieddate") or props.get("hs_timestamp"),
                        "summary": f"{kind.title()} record"})
        return out

    def leftover_scan(self, email: str, phone: Optional[str] = None) -> list[str]:
        """Contacts by email (main or secondary) or phone and notes or tasks quoting the email, held ones included (the caller
        knows which are kept).
        Archived records never show up in HubSpot search, so this cannot see the recycling bin."""
        email_n = email.strip().lower()
        hits = [f"hubspot:contact/{c['id']}" for c in self._contacts(email_n, _digits(phone) if phone else "")]
        hits += [f"hubspot:{kind}/{n['id']}" for kind, n in self._mentions(email_n)]
        return hits

    # --- writes: blocked unless the sandbox switch and portal id both match ------------------------------
    def _assert_sandbox_write(self) -> None:
        if not self.can_erase:
            raise PermissionError("HubSpot changes are switched off. Set ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1 for a sandbox.")
        if self._write_checked:
            return
        expected = os.environ.get("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "").strip()
        if not expected:
            raise PermissionError("Set ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID to the sandbox's hub id before any change.")
        portal = str((self._request("GET", "/account-info/v3/details") or {}).get("portalId", ""))
        if portal != expected:
            raise PermissionError("The token belongs to a different HubSpot account than the sandbox you named: no change made.")
        self._write_checked = True

    def ensure_hold_properties(self) -> None:
        """The two custom contact properties lock() writes. HubSpot refuses to write a property that does not exist, so
        this runs once before the first lock(); "already exists" (409) counts as done. Needs crm.schemas.contacts.write."""
        self._assert_sandbox_write()
        if self._props_ready:
            return
        from app import minimise
        wanted = [("erasure_desk_hold", "Erasure Desk hold"), ("erasure_desk_hold_until", "Erasure Desk hold until")]
        if minimise.mode() == "minimal":
            wanted.append(("erasure_desk_email_hash", "Erasure Desk email (keyed hash)"))
        for name, label in wanted:
            try:
                self._request("POST", "/crm/v3/properties/contacts", json={
                    "name": name, "label": label, "type": "string", "fieldType": "text", "groupName": "contactinformation"})
            except HubSpotError as e:
                if "returned 409" not in str(e):
                    raise
        self._props_ready = True

    def versions(self, pointers: list[str]) -> dict:
        """HubSpot's own last-modified date of each record, read in batches of 100."""
        by_type: dict[str, list[str]] = {}
        for p in pointers:
            try:
                kind, rid = self._split(p)
            except ValueError:
                continue
            by_type.setdefault("contacts" if kind == "contact" else PLURAL[kind], []).append(rid)
        out = {}
        for otype, ids in by_type.items():
            for rid, props in self._batch_read(otype, ids, ["lastmodifieddate", "hs_lastmodifieddate"]).items():
                stamp = props.get("lastmodifieddate") or props.get("hs_lastmodifieddate")
                if stamp:
                    kind = "contact" if otype == "contacts" else ACTIVITIES[otype]
                    out[f"hubspot:{kind}/{rid}"] = stamp
        return out

    def can_vault(self, pointer: str) -> bool:
        """A contact, or an activity that belongs to at most one contact, can be moved into the vault and deleted here.
        An activity shared with another contact stays (it is theirs too) and is held in place."""
        try:
            kind, rid = self._split(pointer)
        except ValueError:
            return False
        if kind == "contact":
            return True
        return len(set(self._associated_ids_of(PLURAL[kind], rid, "contacts"))) <= 1

    def _all_props(self, otype: str) -> list[str]:
        cache = self.__dict__.setdefault("_prop_names", {})
        if otype not in cache:
            try:
                cache[otype] = self._properties(otype)[0]
            except HubSpotError:   # no schema-read scope for this type: the standard fields, and the copy says so
                cache[otype] = sorted(set(STANDARD_PROPS.get(otype, [])) | set(TEXT_FIELDS.get(ACTIVITIES.get(otype, ""), []))
                                      | set(CONTACT_PROPS if otype == "contacts" else []))
                self.__dict__.setdefault("_props_partial", set()).add(otype)
        return cache[otype]

    def snapshot(self, pointer: str):
        """Every property of the record as HubSpot has it now and, for a contact, every call, note, email, meeting and
        task linked to it (all their properties); for an activity, the ids of the contacts and companies it belongs to."""
        kind, rid = self._split(pointer)
        otype = "contacts" if kind == "contact" else PLURAL[kind]
        props = self._batch_read(otype, [rid], self._all_props(otype)).get(str(rid))
        if props is None:
            return None
        linked = []
        if kind == "contact":
            for assoc in ACTIVITIES:
                ids = self._associated_ids(rid, assoc)
                if ids:
                    recs = self._batch_read(assoc, ids, self._all_props(assoc))
                    linked += [{"collection": assoc, "id": i, "record": recs[i]} for i in ids if i in recs]
            links = {"companies": self._associated_ids(rid, "companies")}
        else:
            links = {t: self._associated_ids_of(otype, rid, t) for t in ("contacts", "companies")}
        from app import minimise
        if minimise.mode() == "minimal":   # the whitelist in app/minimise.py, in HubSpot's own property names
            props = self._minimal_copy(otype, props)
            linked = [{**l, "record": self._minimal_copy(l["collection"], l["record"])} for l in linked]
        partial = sorted(self.__dict__.get("_props_partial", set()) & ({otype} | {l["collection"] for l in linked}))
        return {"store": self.name, "pointer": pointer, "collection": otype, "record": props, "links": links,
                "linked": linked, **({"reduced": True} if minimise.mode() == "minimal" else {}), **({"standard_fields_only": partial} if partial else {})}

    @staticmethod
    def _minimal_copy(otype: str, props: dict) -> dict:
        from app import minimise
        from app.connectors.praxis_mongo import pseudonym
        keep = {LIVE_NAME.get(k, k) for k in minimise.KEEP.get(("hubspot", otype), set())} | {"hs_object_id", "createdate", "hs_timestamp"}
        out = {k: v for k, v in props.items() if k in keep and k != "email"}
        if otype == "contacts" and props.get("email"):
            out["erasure_desk_email_hash"] = pseudonym(props["email"])
        return out

    def can_lock(self, pointer: str) -> bool:
        """A contact can be tagged as held. Other records cannot be tagged in HubSpot: in minimal mode they are cut down to
        the whitelist (that is their lock); in full mode they stay as they are until the timer deletes them."""
        from app import minimise
        try:
            kind, _ = self._split(pointer)
        except ValueError:
            return False
        return kind == "contact" or minimise.mode() == "minimal"

    def lock(self, pointer: str, email: str, until: str) -> str:
        """Contacts: opt out of email and tag as held. In minimal mode the held copy is also cut down to the whitelist in
        app/minimise.py, as the mock connectors do. Other records cannot be tagged: in full mode a person must handle them;
        in minimal mode their content is cut (only the date and links stay) and they are held, unless they also belong to
        another contact, which a person must then handle."""
        from app import minimise
        self._assert_sandbox_write()
        kind, rid = self._split(pointer)
        minimal = minimise.mode() == "minimal"
        if kind != "contact":
            if not minimal:
                return "manual_task"
            otype = PLURAL[kind]
            if len(set(self._associated_ids_of(otype, rid, "contacts"))) > 1:
                return "manual_task"   # shared with another contact: cutting it would cut their record too
            return self._cut_to_whitelist(otype, rid, None)
        self.ensure_hold_properties()
        r = self._request("PATCH", f"/crm/v3/objects/contacts/{rid}", allow_404=True, json={"properties": {
            "erasure_desk_hold": "true", "erasure_desk_hold_until": until}})
        if r is None:
            return "not_found"
        self._opt_out(rid, email)   # before any cut: the opt-out needs the contact's own address
        return self._cut_to_whitelist("contacts", rid, email) if minimal else "held"

    def _opt_out(self, rid: str, email: str) -> None:
        """Stops all marketing email to a held contact. By API when switched on, else a tracked task for a person."""
        if os.environ.get("ERASURE_DESK_HUBSPOT_OPTOUT", "manual").strip().lower() != "api":
            self._followups.append(OPTOUT_TASK)
            return
        props = self._batch_read("contacts", [rid], ["email"]).get(str(rid)) or {}
        addr = (props.get("email") or email or "").strip().lower()
        if not addr:
            self._followups.append(OPTOUT_TASK)
            return
        from urllib.parse import quote
        self._request("POST", f"/communication-preferences/v4/statuses/{quote(addr, safe='')}/unsubscribe-all",
                      params={"channel": "EMAIL"})

    def take_followups(self) -> list[str]:
        """Manual tasks the last writes need (read once by erase, then cleared)."""
        out, self._followups = sorted(set(self._followups)), []
        return out

    def settle(self) -> None:
        """Called by erase before its re-check: HubSpot search lags writes by a few seconds."""
        if self._wrote:
            self._sleep(float(os.environ.get("ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", SEARCH_SETTLE_SECONDS)))
            self._wrote = False

    def _properties(self, otype: str) -> tuple[list[str], set[str]]:
        """All property names of a type, and the ones HubSpot will not let anyone write (system and calculated)."""
        data = self._request("GET", f"/crm/v3/properties/{otype}") or {}
        names, read_only = [], set()
        for p in data.get("results", []):
            names.append(p["name"])
            if (p.get("modificationMetadata") or {}).get("readOnlyValue") or p.get("calculated"):
                read_only.add(p["name"])
        return names, read_only

    def _cut_to_whitelist(self, otype: str, rid: str, email: Optional[str]) -> str:
        """Clears every filled, writable property not on the whitelist. Irreversible: only called in minimal mode."""
        from app import minimise
        from app.connectors.praxis_mongo import pseudonym
        keep_logical = minimise.KEEP.get(("hubspot", otype))
        if keep_logical is None:
            return "manual_task"
        keep = {LIVE_NAME[k] for k in keep_logical if k in LIVE_NAME} | (HOLD_PROPS if otype == "contacts" else set())
        names, read_only = self._properties(otype)
        props = self._batch_read(otype, [rid], names).get(str(rid))
        if props is None:
            return "not_found"
        change = {k: "" for k, v in props.items() if v not in (None, "") and k not in keep and k not in read_only}
        if otype == "contacts":
            main = (props.get("email") or email or "").strip().lower()
            if main:
                change["erasure_desk_email_hash"] = pseudonym(main)
        if change:
            self._request("PATCH", f"/crm/v3/objects/{otype}/{rid}", json={"properties": change})
        return "held"

    def erase(self, pointer: str, action: str, email: str, phone: Optional[str]) -> str:
        self._assert_sandbox_write()
        kind, rid = self._split(pointer)
        if action == "redact":
            if kind not in TEXT_FIELDS:
                return "manual_task"
            phone = phone or self._adopted_phone.get(normalise(email))
            fields = TEXT_FIELDS[kind]
            rec = self._request("GET", f"/crm/v3/objects/{PLURAL[kind]}/{rid}", params={"properties": ",".join(fields)},
                                allow_404=True)
            if rec is None:
                return "not_found"
            changed = {}
            for f in fields:
                old = (rec.get("properties") or {}).get(f) or ""
                new = redact_address(old, email) if email else old   # whole address only (tagged forms only when no exact)
                new = redact_text(new, None, phone)                 # the phone however it is written
                if new != old:
                    changed[f] = new
            if not changed:
                return "manual_task"   # nothing in the text is removable by address or number (e.g. it only names the person)
            self._request("PATCH", f"/crm/v3/objects/{PLURAL[kind]}/{rid}", json={"properties": changed})
            return "redacted"
        if kind == "contact":  # permanent: HubSpot's GDPR delete, not the recoverable recycling-bin delete
            # HubSpot's GDPR delete leaves the contact's calls and tasks behind, unlinked, where nothing can find them
            # again (help page "Understand restorable and permanent contact deletions"). Archive them first. They then
            # sit in the recycling bin for up to 90 days before HubSpot removes them. Unproven on a real account.
            # A call or task that also involves another contact is left alone (it is theirs too).
            for assoc in ORPHANED_BY_GDPR_DELETE:
                for i in self._associated_ids(rid, assoc):
                    others = set(self._associated_ids_of(assoc, i, "contacts")) - {rid}
                    if not others:
                        self._request("DELETE", f"/crm/v3/objects/{assoc}/{i}", allow_404=True)
            r = self._request("POST", "/crm/v3/objects/contacts/gdpr-delete", json={"objectId": rid}, allow_404=True)
            return "deleted" if r is not None else "not_found"
        r = self._request("DELETE", f"/crm/v3/objects/{PLURAL[kind]}/{rid}", allow_404=True)
        # 404 usually means the contact's own permanent delete, earlier in the same run, already took it: not a failure.
        return "archived_recoverable" if r is not None else "already_gone"  # stays in HubSpot's recycling bin for a while

    def erase_many(self, items: list[tuple[str, str]], emails: list[str], phone: Optional[str]) -> dict:
        """Deletes and redacts activities (calls, notes, tasks, emails, meetings) 100 at a time: batch archive, and batch
        read + batch update for redactions. Contacts are left to erase() (they need the permanent GDPR delete).
        Returns {pointer: result} for the items it handled."""
        self._assert_sandbox_write()
        phone = phone or next((self._adopted_phone[normalise(e)] for e in emails if normalise(e) in self._adopted_phone), None)
        out: dict[str, str] = {}
        dels: dict[str, list[str]] = {}
        reds: dict[str, list[str]] = {}
        for ptr, action in items:
            kind, rid = self._split(ptr)
            if kind == "contact":
                continue
            if action == "redact":
                if kind in TEXT_FIELDS:
                    reds.setdefault(kind, []).append(rid)
            elif action == "delete":
                dels.setdefault(kind, []).append(rid)
        for kind, ids in reds.items():
            fields = TEXT_FIELDS[kind]
            for i in range(0, len(ids), BATCH):
                chunk = ids[i:i + BATCH]
                recs = self._batch_read(PLURAL[kind], chunk, fields)
                updates = []
                for rid in chunk:
                    if rid not in recs:
                        out[f"hubspot:{kind}/{rid}"] = "not_found"
                        continue
                    changed = {}
                    for f in fields:
                        old = recs[rid].get(f) or ""
                        new = old
                        for em in emails:
                            new = redact_address(new, em)
                        new = redact_text(new, None, phone)
                        if new != old:
                            changed[f] = new
                    if changed:
                        updates.append({"id": rid, "properties": changed})
                    out[f"hubspot:{kind}/{rid}"] = "redacted" if changed else "manual_task"
                if updates:
                    self._request("POST", f"/crm/v3/objects/{PLURAL[kind]}/batch/update", json={"inputs": updates})
        for kind, ids in dels.items():
            for i in range(0, len(ids), BATCH):
                chunk = ids[i:i + BATCH]
                self._request("POST", f"/crm/v3/objects/{PLURAL[kind]}/batch/archive",
                              json={"inputs": [{"id": x} for x in chunk]})
                for rid in chunk:   # stays in HubSpot's recycling bin for a while, like a single DELETE
                    out[f"hubspot:{kind}/{rid}"] = "archived_recoverable"
        return out

    @staticmethod
    def _split(pointer: str) -> tuple[str, str]:
        kind, rid = pointer.split(":", 1)[1].split("/", 1)
        if kind != "contact" and kind not in PLURAL:
            raise ValueError("unknown HubSpot pointer")
        return kind, rid

    def peek(self, pointer: str, fields: list[str]) -> dict:
        kind, rid = self._split(pointer)
        otype = "contacts" if kind == "contact" else PLURAL[kind]
        rec = self._request("GET", f"/crm/v3/objects/{otype}/{rid}", params={"properties": ",".join(fields)}, allow_404=True)
        if rec is None:
            return {}
        return {k: v for k, v in (rec.get("properties") or {}).items() if k in fields}
