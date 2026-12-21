"""Smartlead connector, mock mode.

Smartlead holds the cold-email side: leads in campaigns, the emails sent to them, replies, and a
global block list. Shapes follow what outrider pushes (email, first and last name, company, website,
custom fields) per the HubSpot data trace note (outrider smartlead/client.go).

Erase deletes the lead and its email history. Replies that quote the person in a shared thread are redacted.
The block list is NOT touched: a block list needs the plain email, which conflicts with keeping only a hash.
That trade-off is an open decision (see the data map page).
"""

from __future__ import annotations

import re

from app.connectors.base import Finding, Rec, fingerprint
from app.matching import email_relation, extract_emails, extract_phones, mentions, redact_text
from app.connectors.json_mock import JsonMockConnector


class SmartleadMockConnector(JsonMockConnector):
    name = "smartlead"

    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        data = self._load()
        e = email.strip().lower()
        h = fingerprint(e)
        out: list[Finding] = []
        lead_ids, low_leads = set(), set()
        for lead in data["leads"]:
            rel = email_relation(lead["email"], e)
            if rel:
                lead_ids.add(lead["id"])
                if rel == "plus":
                    low_leads.add(lead["id"])  # same mailbox with a +tag: a human decides
                if lead.get("restricted"):
                    continue
                fields = [k for k, v in lead.items() if v and k != "id"]
                out.append(Finding(self.name, "lead", f"smartlead:leads/{lead['id']}", "email", h, "personal_data",
                                   f"Lead in campaign '{lead.get('campaign', '?')}' with {len(fields)} fields "
                                   f"including {len(lead.get('custom_fields', {}))} custom fields",
                                   confidence="low" if lead["id"] in low_leads else "high",
                                   record_date=lead.get("last_activity")))
        for m in data["messages"]:
            if m.get("restricted"):
                continue
            linked = m["lead_id"] in lead_ids
            quoted = mentions(m.get("body", ""), e)
            if linked or quoted:
                out.append(Finding(self.name, "message", f"smartlead:messages/{m['id']}",
                                   "association" if linked else "text", h, "personal_data",
                                   f"{m['direction'].title()} email" + ("" if linked else " that quotes the person"),
                                   "delete" if linked else "redact",
                                   confidence="low" if m["lead_id"] in low_leads else "high", record_date=m.get("date")))
        return out

    def iter_records(self) -> list:
        data = self._load()
        out = []
        for lead in data["leads"]:
            name = f"{lead.get('first_name', '')} {lead.get('last_name', '')}".strip()
            out.append(Rec(self.name, f"smartlead:leads/{lead['id']}", "lead", "personal_data", "Lead record",
                           lead.get("last_activity"), "delete", own_id=f"smartlead:{lead['id']}", emails=[lead["email"]],
                           names=[name] if name else [], addresses=[lead["address"]] if lead.get("address") else [],
                           held=bool(lead.get("restricted"))))
        for m in data["messages"]:
            linked = m.get("lead_id")
            body = m.get("body", "")
            out.append(Rec(self.name, f"smartlead:messages/{m['id']}", "message", "personal_data", "Email in a campaign",
                           m.get("date"), "delete", links=[f"smartlead:{linked}"] if linked else [],
                           text_emails=extract_emails(body), text_phones=extract_phones(body), held=bool(m.get("restricted"))))
        return out

    def erase(self, pointer: str, action: str, email: str, phone: str | None) -> str:
        coll, rid = self._split(pointer)
        data = self._load()
        for i, rec in enumerate(data[coll]):
            if rec["id"] != rid:
                continue
            if action == "redact":
                rec["body"] = redact_text(rec["body"], email)
                result = "redacted"
            else:
                del data[coll][i]
                result = "deleted"
            self._save(data)
            return result
        return "not_found"
