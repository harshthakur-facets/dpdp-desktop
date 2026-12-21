"""Free-text scan: where do people appear in notes and comments, beyond their contact record?

Runs the PII finder over free-text fields of connected stores (mock HubSpot notes and calls for now).
Output has entity counts only, never the text itself.
"""

from __future__ import annotations

from app.connectors import ALL_CONNECTORS
from app.pii import engine_name, find_pii


def scan(roots=None) -> dict:
    rows = []
    for c in ALL_CONNECTORS:
        if c.name != "hubspot":
            continue
        data = c._load()
        for kind in ("notes", "calls"):
            for item in data.get(kind, []):
                hits = find_pii(item.get("body", ""))
                counts: dict[str, int] = {}
                for h in hits:
                    counts[h["type"]] = counts.get(h["type"], 0) + 1
                rows.append({"where": f"hubspot:{kind[:-1]}/{item['id']}", "company": item.get("company", ""),
                             "linked_to_contact": bool(item.get("contact_id")), "entities": counts})
    unlinked = [r for r in rows if r["entities"] and not r["linked_to_contact"]]
    return {"engine": engine_name(), "records": len(rows), "with_pii": sum(1 for r in rows if r["entities"]),
            "unlinked_with_pii": len(unlinked), "rows": rows}
