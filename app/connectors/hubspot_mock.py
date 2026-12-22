"""HubSpot connector, mock mode.

Reads fake HubSpot data instead of calling the HubSpot API. Same output shape
as the real connector will have, so the rest of the app does not change when
we switch to a read-only token later.

mock_data/hubspot.json is the clean seed and is never changed.
Erasing works on a copy, mock_data/hubspot_state.json, so you can reset the demo.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from app.connectors.base import Connector, Finding, Rec, fingerprint
from app import minimise
from app.matching import email_relation, extract_emails, extract_phones, mentions, record_mentions, redact_text

MOCK_DIR = Path(__file__).resolve().parents[2] / "mock_data"
SEED_FILE = MOCK_DIR / "hubspot.json"
STATE_FILE = MOCK_DIR / "hubspot_state.json"


def _digits(phone: str) -> str:
    return re.sub(r"\D", "", phone or "")[-10:]


class HubSpotMockConnector(Connector):
    name = "hubspot"
    read_only = True
    can_erase = True  # mock only: it edits the local state file, never real HubSpot

    def __init__(self, seed: Path = SEED_FILE, state: Path = STATE_FILE):
        self.seed, self.state = seed, state

    # --- mock storage helpers -------------------------------------------
    def reset(self) -> None:
        shutil.copyfile(self.seed, self.state)

    def _load(self) -> dict:
        if not self.state.exists():
            self.reset()
        return json.loads(self.state.read_text())

    def _save(self, data: dict) -> None:
        self.state.write_text(json.dumps(data, indent=2))

    # --- discovery ---------------------------------------------------------
    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        data = self._load()
        email_n = email.strip().lower()
        phone_n = _digits(phone) if phone else ""
        findings: list[Finding] = []
        contact_ids: set[str] = set()
        adopted = ""
        low_ids: set[str] = set()  # contacts matched by phone only: might be a different person

        # 1. Contacts matched by email or phone.
        for c in data["contacts"]:
            matched_on = None
            rels = [email_relation(a, email_n) for a in [c.get("email", "")] + list(c.get("additional_emails", []))]
            if "exact" in rels:
                matched_on = "email"            # the main address or a secondary address on the contact
            elif "plus" in rels:
                matched_on = "email_variant"    # the same mailbox with a +tag: probably the same person, a human decides
            elif phone_n and _digits(c.get("phone", "")) == phone_n:
                matched_on = "phone"
            if not matched_on:
                continue
            contact_ids.add(c["id"])  # even a held contact still owns its calls and notes
            if c.get("restricted"):
                continue  # already held for its legal period: out of active use, owned by the hold timer
            if matched_on in ("phone", "email_variant"):
                low_ids.add(c["id"])
            # Once we know the contact, its phone is also an identifier.
            adopted = adopted or _digits(c.get("phone", ""))  # only used to spot the number in free text, never to match other contacts
            filled = [k for k, v in c.items() if v and k != "id"]
            findings.append(Finding(
                store=self.name, record_type="contact",
                pointer=f"hubspot:contact/{c['id']}", matched_on=matched_on,
                value_hash=fingerprint(phone_n if matched_on == "phone" else email_n),
                retention_class="personal_data",
                summary=f"Contact record with {len(filled)} filled fields ({', '.join(sorted(filled))})",
                confidence="low" if c["id"] in low_ids else "high", record_date=c.get("last_activity"),
            ))

        # 2. Calls and notes linked to that contact, or quoting the email/phone in free text.
        for kind in ("calls", "notes"):
            for item in data.get(kind, []):
                if item.get("restricted"):
                    continue
                linked = item.get("contact_id") in contact_ids
                in_text = mentions(item.get("body", ""), email_n, phone_n or adopted or None)
                if not (linked or in_text):
                    continue
                findings.append(Finding(
                    store=self.name, record_type=kind[:-1],
                    pointer=f"hubspot:{kind[:-1]}/{item['id']}",
                    matched_on="association" if linked else "text",
                    value_hash=fingerprint(email_n),
                    retention_class="personal_data",
                    summary=(f"{kind[:-1].title()} on company {item.get('company', '?')}"
                             + (" linked to the contact" if linked else " that mentions the person in its text")),
                    # A company note that only mentions the person is shared: redact, don't delete.
                    action="delete" if linked else "redact",
                    confidence="low" if item.get("contact_id") in low_ids else "high", record_date=item.get("date"),
                ))
        return findings

    def iter_records(self) -> list:
        data = self._load()
        out = []
        for c in data["contacts"]:
            name = f"{c.get('firstname', '')} {c.get('lastname', '')}".strip()
            out.append(Rec(self.name, f"hubspot:contact/{c['id']}", "contact", "personal_data",
                           "Contact record", c.get("last_activity"), "delete", own_id=f"hubspot:{c['id']}",
                           emails=[c.get("email", "")] + list(c.get("additional_emails", [])), phones=[c.get("phone", "")],
                           names=[name] if name else [], addresses=[c["address"]] if c.get("address") else [],
                           ids=[f"acct:{c['app_user_id']}"] if c.get("app_user_id") else [], held=bool(c.get("restricted"))))
        for kind in ("calls", "notes"):
            for it in data.get(kind, []):
                linked = it.get("contact_id")
                body = it.get("body", "")
                out.append(Rec(self.name, f"hubspot:{kind[:-1]}/{it['id']}", kind[:-1], "personal_data",
                               f"{kind[:-1].title()} record", it.get("date"), "delete" if linked else "redact",
                               links=[f"hubspot:{linked}"] if linked else [],
                               text_emails=[] if linked else extract_emails(body),
                               text_phones=[] if linked else extract_phones(body), held=bool(it.get("restricted"))))
        return out

    def leftover_scan(self, email: str, phone: str | None = None) -> list[str]:
        """Searches every field of every record for the email or phone, not just the places discover() looks."""
        hits = []
        for coll, recs in self._load().items():
            if coll.startswith("_") or coll == "lists":
                continue
            for rec in recs:
                if record_mentions(rec, email, phone):
                    hits.append(f"hubspot:{ {'contacts': 'contact', 'calls': 'call', 'notes': 'note'}.get(coll, coll) }/{rec.get('id')}")
        return hits

    def peek(self, pointer: str, fields: list[str]) -> dict:
        data = self._load()
        _, rest = pointer.split(":", 1)
        rtype, rid = rest.split("/", 1)
        coll = {"contact": "contacts", "call": "calls", "note": "notes"}[rtype]
        rec = next((r for r in data[coll] if r["id"] == rid), None)
        if rec is None:
            return {}
        return {k: rec[k] for k in fields if k in rec and k not in {"restricted", "active", "keep_until"}}

    def raw_records(self) -> dict:
        data = self._load()
        return {f"hubspot:{coll[:-1]}/{r['id']}": r for coll in ("contacts", "calls", "notes") for r in data.get(coll, [])}

    def versions(self, pointers: list[str]) -> dict:
        data = self._load()
        out = {}
        for p in pointers:
            rtype, rid = p.split(":", 1)[1].split("/", 1)
            coll = {"contact": "contacts", "call": "calls", "note": "notes"}.get(rtype)
            rec = next((r for r in data.get(coll, []) if r["id"] == rid), None) if coll else None
            if rec is not None:
                out[p] = self.content_stamp(rec)
        return out

    def can_vault(self, pointer: str) -> bool:
        return pointer.split(":", 1)[1].split("/", 1)[0] in ("contact", "call", "note")

    def snapshot(self, pointer: str):
        """The record, and for a contact its calls and notes, as they are now."""
        import copy
        data = self._load()
        rtype, rid = pointer.split(":", 1)[1].split("/", 1)
        coll = {"contact": "contacts", "call": "calls", "note": "notes"}[rtype]
        rec = next((r for r in data[coll] if r["id"] == rid), None)
        if rec is None:
            return None
        if coll == "contacts":
            linked = [{"collection": c2, "id": r["id"], "record": copy.deepcopy(r)}
                      for c2 in ("calls", "notes") for r in data.get(c2, []) if r.get("contact_id") == rid]
        else:
            linked = [{"collection": "contacts", "id": r["id"], "record": {"id": r["id"]}}
                      for r in data.get("contacts", []) if r["id"] == rec.get("contact_id")]
        return {"store": self.name, "pointer": pointer, "collection": coll, "record": copy.deepcopy(rec), "linked": linked}

    def lock(self, pointer: str, email: str, until: str) -> str:
        """Removes the record from active use (no sync, no outreach) and keeps a restricted copy until `until`."""
        data = self._load()
        _, rest = pointer.split(":", 1)
        rtype, rid = rest.split("/", 1)
        coll = {"contact": "contacts", "call": "calls", "note": "notes"}[rtype]
        for rec in data[coll]:
            if rec["id"] == rid:
                rec["restricted"], rec["active"], rec["keep_until"] = True, False, until
                if coll == "contacts":
                    rec["hs_email_optout"] = True  # never emailed again while the copy is kept
                rec2 = minimise.reduce(self.name, coll, rec)
                if rec2 is not rec:
                    rec.clear()
                    rec.update(rec2)
                self._save(data)
                return "held"
        return "not_found"

    # --- ad-sync lists (the source of ad audiences) -------------------------------------
    def _contact_ids(self, pointers) -> set:
        return {p.split("/", 1)[1] for p in pointers if p.startswith("hubspot:contact/")}

    def audience_lists(self, pointers) -> dict:
        """{platform: [list ids]} the given contacts are on. Lists with no 'platform' do not feed ads and are ignored."""
        ids, out = self._contact_ids(pointers), {}
        for lst in self._load().get("lists", []):
            if lst.get("platform") and ids & set(lst.get("contact_ids", [])):
                out.setdefault(lst["platform"], []).append(lst["id"])
        return out

    def remove_from_audience_lists(self, pointers) -> dict:
        """Takes the contacts off every ad-sync list. Other lists and other members are left as they are.
        Returns {platform: memberships removed}."""
        data, ids, out = self._load(), self._contact_ids(pointers), {}
        for lst in data.get("lists", []):
            if not lst.get("platform"):
                continue
            keep = [c for c in lst.get("contact_ids", []) if c not in ids]
            if len(keep) != len(lst.get("contact_ids", [])):
                out[lst["platform"]] = out.get(lst["platform"], 0) + len(lst["contact_ids"]) - len(keep)
                lst["contact_ids"] = keep
        if out:
            self._save(data)
        return out

    # --- erase (mock) ----------------------------------------------------------
    def erase(self, pointer: str, action: str, email: str, phone: str | None) -> str:
        data = self._load()
        _, rest = pointer.split(":", 1)
        rtype, rid = rest.split("/", 1)
        coll = {"contact": "contacts", "call": "calls", "note": "notes"}[rtype]
        for i, rec in enumerate(data[coll]):
            if rec["id"] != rid:
                continue
            if action == "redact":
                rec["body"] = redact_text(rec.get("body", ""), email, phone)
                result = "redacted"
            else:
                del data[coll][i]
                result = "deleted"
                if coll == "contacts":   # as in HubSpot: a deleted contact leaves every list
                    for lst in data.get("lists", []):
                        lst["contact_ids"] = [c for c in lst.get("contact_ids", []) if c != rid]
            self._save(data)
            return result
        return "not_found"
