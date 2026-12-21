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

from app.connectors.base import Connector, Finding, fingerprint
from app.matching import mentions, redact_text

BASE_URL = "https://api.hubapi.com"
CONTACT_PROPS = ["email", "hs_additional_emails", "phone", "mobilephone", "firstname", "lastname", "jobtitle", "company",
                 "lastmodifieddate", "erasure_desk_hold"]
# HubSpot adds these to every answer; they say nothing about the person
SYSTEM_PROPS = {"lastmodifieddate", "erasure_desk_hold", "hs_object_id", "createdate", "hs_lastmodifieddate"}
# Free-text records that can quote the person while belonging to someone else (Outrider writes a prospect's reply into a
# company note and an owner task). Searched by text; the person is cut out of them, the record stays.
ORPHANED_BY_GDPR_DELETE = ("calls", "tasks")
TEXT_FIELDS = {"note": ["hs_note_body"], "task": ["hs_task_body", "hs_task_subject"]}
# activity type (URL name) -> pointer name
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
            data = self._request("POST", f"/crm/v3/objects/{object_type}/batch/read",
                                 json={"properties": props, "inputs": [{"id": x} for x in ids[i:i + 100]]})
            for r in data.get("results", []):
                out[str(r["id"])] = r.get("properties", {})
        return out

    def _contacts(self, email: str, phone_digits: str) -> list:
        groups = [{"filters": [{"propertyName": "email", "operator": "EQ", "value": email}]},
                  {"filters": [{"propertyName": "hs_additional_emails", "operator": "CONTAINS_TOKEN", "value": email}]}]
        if phone_digits:
            groups.append({"filters": [{"propertyName": "hs_searchable_calculated_phone_number",
                                        "operator": "CONTAINS_TOKEN", "value": phone_digits}]})
        return self._search("contacts", groups, CONTACT_PROPS)

    def _mentions(self, email: str) -> list[tuple[str, dict]]:
        """Notes and tasks whose text quotes the address, as (kind, record). Best effort: HubSpot tokenises text, so an
        address in free text may not always match; each hit is confirmed against the text itself."""
        out = []
        for kind, fields in TEXT_FIELDS.items():
            # HubSpot does not say how it splits text into tokens. Ask both ways: the whole address as one token, and
            # every piece of it (asha AND rao AND example AND com) in the same field. Each hit is then confirmed below.
            pieces = [x for x in re.split(r"[^a-z0-9]+", email) if x][:6]
            groups = []
            for f in fields:
                groups.append({"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": email}]})
                if len(pieces) > 1:
                    groups.append({"filters": [{"propertyName": f, "operator": "CONTAINS_TOKEN", "value": x} for x in pieces]})
            try:
                rows = self._search(PLURAL[kind], groups, fields + ["hs_timestamp"])
            except HubSpotError as e:
                self._gap(f"{PLURAL[kind]} text", e)
                continue
            for r in rows:
                text = " ".join((r.get("properties", {}).get(f) or "") for f in fields)
                # Whole address only: priya.nair@example.com must not match inside priya.nair@example.com.au
                if mentions(text, email):
                    out.append((kind, r))
        return out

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
        for c in self._contacts(email_n, phone_n):   # contacts are the core: if they cannot be read, the search fails
            cid, p = str(c["id"]), c.get("properties", {})
            by_email = email_n in self._emails_of(p)
            by_secondary = by_email and (p.get("email") or "").lower() != email_n
            contact_ids.append(cid)
            if not by_email:
                low.add(cid)  # matched on phone only: might be someone else
            phone_n = phone_n or _digits(p.get("phone") or p.get("mobilephone") or "")
            if p.get("erasure_desk_hold") == "true":
                continue  # already held for its legal period; it still owns its calls and notes below
            filled = sorted(k for k, v in p.items() if v and k not in SYSTEM_PROPS)
            findings.append(Finding(
                store=self.name, record_type="contact", pointer=f"hubspot:contact/{cid}",
                matched_on=("secondary_email" if by_secondary else "email") if by_email else "phone",
                value_hash=fingerprint(email_n if by_email else phone_n), retention_class="personal_data",
                summary=f"Contact record with {len(filled)} filled fields ({', '.join(filled)})",
                confidence="low" if cid in low else "high", record_date=p.get("lastmodifieddate")))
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
        for kind, n in self._mentions(email_n):
            if f"{kind}/{n['id']}" in linked:
                continue
            findings.append(Finding(
                store=self.name, record_type=kind, pointer=f"hubspot:{kind}/{n['id']}", matched_on="text",
                value_hash=fingerprint(email_n), retention_class="personal_data",
                summary=f"{kind.title()} that mentions the person in its text", action="redact",
                record_date=n.get("properties", {}).get("hs_timestamp")))
        return findings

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
            fields = TEXT_FIELDS[kind]
            rec = self._request("GET", f"/crm/v3/objects/{PLURAL[kind]}/{rid}", params={"properties": ",".join(fields)},
                                allow_404=True)
            if rec is None:
                return "not_found"
            changed = {}
            for f in fields:
                old = (rec.get("properties") or {}).get(f) or ""
                new = redact_text(old, email or None, phone)   # whole address only; the phone however it is written
                if new != old:
                    changed[f] = new
            if changed:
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
                            new = redact_text(new, em, None)
                        new = redact_text(new, None, phone)
                        if new != old:
                            changed[f] = new
                    if changed:
                        updates.append({"id": rid, "properties": changed})
                    out[f"hubspot:{kind}/{rid}"] = "redacted"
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
