"""Plain words for one record on the request page: what it is, what is in it, how it was found, what will happen, and why.
Nothing here holds or shows the record's values."""

from __future__ import annotations

from datetime import date

# record type -> (what it is, the kinds of data in it)
KINDS = {
    "contact": ("Contact card", ["name", "email", "phone", "job"]),
    "lead": ("Sales lead", ["name", "email", "job"]),
    "customer": ("Billing contact", ["name", "email"]),
    "invoice": ("Invoice", ["billing"]),
    "note": ("Note", ["notes"]),
    "call": ("Call record", ["calls"]),
    "email": ("Email", ["emails"]),
    "message": ("Campaign email", ["emails"]),
    "meeting": ("Meeting", ["meetings"]),
    "task": ("Task", ["tasks"]),
    "task_text": ("Task description", ["tasks"]),
    "comment": ("Comment", ["comments"]),
    "comment_text": ("Comment by someone else", ["comments"]),
    "assignment": ("Task assignment", ["name", "email"]),
    "user": ("User account", ["name", "email"]),
    "membership": ("Team membership", ["email"]),
    "session": ("Chat", ["chats"]),
    "artifact": ("File from their chats", ["files"]),
    "memory": ("AI memory about them", ["AI memory"]),
    "feedback": ("Rating they gave", ["ratings"]),
    "audit_row": ("Activity log entry", ["email", "activity log"]),
    "command_log": ("Command log entry", ["email", "commands run"]),
    "access_log": ("Repository access log entry", ["email", "activity log"]),
    "log_mention": ("Log entry that mentions them", ["email"]),
}
# the order kinds of data are listed in the summary (the page's script keeps the same order)
ORDER = ["name", "email", "phone", "job", "chats", "files", "AI memory", "notes", "calls", "emails", "meetings", "tasks",
         "comments", "ratings", "activity log", "billing", "other details"]

FOUND = {
    "email": "Has their email address", "secondary_email": "Has their other email address",
    "email_variant": "Has an email that looks like theirs", "text": "Mentions their email",
    "text_variant": "Mentions an email that looks like theirs", "name": "Has the same name", "name_text": "Mentions their name",
    "phone": "Has the same phone number", "phone_text": "Mentions their phone number",
    "association": "Linked to their other records", "alias": "Has their email address", "account": "Belongs to their account",
    "detail": "Matches the details you typed",
}


def describe(item: dict, store_name: str) -> dict:
    kind, holds = KINDS.get(item["record_type"], (item["record_type"].replace("_", " ").capitalize(), ["other details"]))
    return {"kind": kind, "holds": holds, "found": FOUND.get(item["matched_on"] or "", "Linked to them"),
            "when": "Last changed" if item["record_type"] in ("contact", "lead", "customer", "user") else "Dated",
            "store": store_name}


def why(item: dict) -> str:
    """Why this happens to it, in one short sentence."""
    if item["action"] == "redact":
        return "Other people's information is in it too."
    if item["action"] == "delete":
        return "We have no reason to keep it."
    if item["action"] == "hold":
        if item.get("hold_until") and item["hold_until"] <= date.today().isoformat():
            return "Its one year is already over."
        return {"billing": "Tax law says to keep invoices for 8 years.",
                "processing_log": "The law says to keep activity logs for one year."}.get(
            item["retention_class"], "The law says to keep it for one year.")
    return ""
