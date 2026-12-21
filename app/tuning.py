"""Numbers for choosing the settings (app/settings.py) after a trial period: how often each cap was hit, and how far
down a chain of hops reviewers actually found records worth ticking.

    python -m app.tuning

Counts only. It never prints a record's values.
"""

from __future__ import annotations

import json

from app import db, settings


def summary(conn) -> dict:
    out = {"requests": conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0], "capped": 0, "too_common": 0, "too_short": 0}
    for e in conn.execute("SELECT detail FROM audit_events WHERE action = 'jump_ran'"):
        d = json.loads(e["detail"] or "{}")
        out["capped"] += 1 if d.get("capped") else 0
        out["too_common"] += 1 if d.get("too_common") else 0
        out["too_short"] += 1 if d.get("too_short") else 0
    by_hops: dict = {}
    for r in conn.execute("SELECT hops, include_item, confidence, result FROM manifest_items WHERE hops IS NOT NULL"):
        if r["confidence"] != "low":
            continue
        jumps = sum(1 for h in json.loads(r["hops"] or "[]") if h.get("via") not in ("association", "email", "text_email"))
        b = by_hops.setdefault(jumps, {"shown_as_possible": 0, "ticked_by_reviewer": 0})
        b["shown_as_possible"] += 1
        b["ticked_by_reviewer"] += 1 if r["result"] and r["result"] != "skipped_by_reviewer" else 0
    out["possible_records_by_hops"] = dict(sorted(by_hops.items()))
    bulk = conn.execute("SELECT COUNT(*) FROM audit_events WHERE action = 'erasure_approved' AND detail LIKE '%second_approver\": \"%'").fetchone()[0]
    out["approvals_needing_second_approver"] = bulk
    out["settings_now"] = dict(settings.VALUES)
    out["how_to_read"] = ("If capped or too_common is high, raise max_candidates / max_people. If reviewers almost never tick "
                          "possible records at the deepest hop count, lower max_jumps.")
    return out


if __name__ == "__main__":
    with db.connect() as c:
        print(json.dumps(summary(c), indent=2))
