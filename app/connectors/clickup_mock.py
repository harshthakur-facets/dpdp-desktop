"""ClickUp connector, mock mode.

Where a person shows up in ClickUp: tasks assigned to them, comments they wrote, and free text
(task descriptions and comments) that mentions them. Erasing does the least damage that still removes them:
comments they wrote are deleted, assignments are removed, and mentions inside other people's text are redacted.
The task itself is company work and stays.
"""

from __future__ import annotations

import re

from app.connectors.base import Finding, Rec, fingerprint
from app.matching import extract_emails, extract_phones, mentions, redact_text
from app.connectors.json_mock import JsonMockConnector


class ClickUpMockConnector(JsonMockConnector):
    name = "clickup"

    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        data = self._load()
        e = email.strip().lower()
        h = fingerprint(e)
        out: list[Finding] = []
        for t in data["tasks"]:
            if t.get("restricted"):
                continue
            if e in [a.lower() for a in t.get("assignees", [])]:
                out.append(Finding(self.name, "assignment", f"clickup:tasks/{t['id']}#assignee", "email", h, "personal_data",
                                   f"Assigned on task '{t['name']}' (list {t.get('list', '?')})", "redact"))
            if mentions(t.get("description", ""), e):
                out.append(Finding(self.name, "task_text", f"clickup:tasks/{t['id']}#description", "text", h, "personal_data",
                                   f"Task '{t['name']}' description mentions the person", "redact"))
        for c in data["comments"]:
            if c.get("restricted"):
                continue
            if c["author"].lower() == e:
                out.append(Finding(self.name, "comment", f"clickup:comments/{c['id']}", "email", h, "personal_data",
                                   "Comment written by the person", record_date=c.get("date")))
            elif mentions(c["body"], e):
                out.append(Finding(self.name, "comment_text", f"clickup:comments/{c['id']}", "text", h, "personal_data",
                                   "Comment by someone else that mentions the person", "redact"))
        return out

    def iter_records(self) -> list:
        data = self._load()
        out = []
        for t in data["tasks"]:
            if t.get("assignees"):
                out.append(Rec(self.name, f"clickup:tasks/{t['id']}#assignee", "assignment", "personal_data",
                               "Task assignment", None, "redact", text_emails=[a.lower() for a in t["assignees"]],
                               held=bool(t.get("restricted"))))
            out.append(Rec(self.name, f"clickup:tasks/{t['id']}#description", "task_text", "personal_data",
                           "Task description", None, "redact", text_emails=extract_emails(t.get("description", "")),
                           text_phones=extract_phones(t.get("description", "")), held=bool(t.get("restricted"))))
        for c in data["comments"]:
            out.append(Rec(self.name, f"clickup:comments/{c['id']}", "comment", "personal_data", "Comment",
                           c.get("date"), "delete", emails=[c["author"]], text_emails=extract_emails(c.get("body", "")),
                           text_phones=extract_phones(c.get("body", "")), held=bool(c.get("restricted"))))
        return out

    def erase(self, pointer: str, action: str, email: str, phone: str | None) -> str:
        coll, rid_part = self._split(pointer)
        rid, _, part = rid_part.partition("#")
        data = self._load()
        for i, rec in enumerate(data[coll]):
            if rec["id"] != rid:
                continue
            if part == "assignee":
                rec["assignees"] = [a for a in rec["assignees"] if a.lower() != email.lower()]
                result = "redacted"
            elif part == "description":
                rec["description"] = redact_text(rec["description"], email)
                result = "redacted"
            elif action == "redact":
                rec["body"] = redact_text(rec["body"], email)
                result = "redacted"
            else:
                del data[coll][i]
                result = "deleted"
            self._save(data)
            return result
        return "not_found"
