"""Billing records, mock mode: customers and invoices. Invoices must be kept (Companies Act s.128(5): at least 8 financial
years), so a request never deletes an invoice that is still inside its period: it is held, then deleted by the timer."""

from __future__ import annotations

from app.connectors.base import Finding, Rec, fingerprint
from app.connectors.json_mock import JsonMockConnector
from app.matching import email_relation


class BillingMockConnector(JsonMockConnector):
    name = "billing"

    def discover(self, email: str, phone: str | None = None) -> list[Finding]:
        data = self._load()
        e = email.strip().lower()
        h = fingerprint(e)
        out: list[Finding] = []
        cust_ids, low = set(), set()
        for c in data["customers"]:
            rel = email_relation(c["email"], e)
            if not rel:
                continue
            cust_ids.add(c["id"])
            if rel == "plus":
                low.add(c["id"])
            if c.get("restricted"):
                continue
            out.append(Finding(self.name, "customer", f"billing:customers/{c['id']}", "email", h, "personal_data",
                               "Billing contact record (name and email)", confidence="low" if c["id"] in low else "high",
                               record_date=c.get("last_activity")))
        for inv in data["invoices"]:
            if inv.get("customer_id") not in cust_ids and email_relation(inv.get("email", ""), e) is None:
                continue
            if inv.get("restricted"):
                continue
            out.append(Finding(self.name, "invoice", f"billing:invoices/{inv['id']}", "association", h, "billing",
                               f"Invoice {inv['number']} (kept as a financial record)",
                               confidence="low" if inv.get("customer_id") in low else "high", record_date=inv.get("date")))
        return out

    def iter_records(self) -> list:
        data = self._load()
        out = []
        for c in data["customers"]:
            out.append(Rec(self.name, f"billing:customers/{c['id']}", "customer", "personal_data", "Billing contact record",
                           c.get("last_activity"), "delete", own_id=f"billing:{c['id']}", emails=[c["email"]],
                           names=[c["name"]] if c.get("name") else [], addresses=[c["address"]] if c.get("address") else [],
                           held=bool(c.get("restricted"))))
        for i in data["invoices"]:
            out.append(Rec(self.name, f"billing:invoices/{i['id']}", "invoice", "billing", "Invoice (financial record)",
                           i.get("date"), "delete", links=[f"billing:{i['customer_id']}"] if i.get("customer_id") else [],
                           emails=[i["email"]] if i.get("email") and not i.get("customer_id") else [],
                           held=bool(i.get("restricted"))))
        return out

    def erase(self, pointer: str, action: str, email: str, phone: str | None) -> str:
        coll, rid = self._split(pointer)
        data = self._load()
        for i, rec in enumerate(data[coll]):
            if rec["id"] == rid:
                del data[coll][i]
                self._save(data)
                return "deleted"
        return "not_found"
