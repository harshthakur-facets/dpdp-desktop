"""Hunt the hard cases seeded by testbed/hubspot_live_seed.py with the REAL connector, on a HubSpot developer TEST account.

    python -m testbed.hubspot_live_hunt              # find only (read-only), scored against the answer key
    python -m testbed.hubspot_live_hunt --act        # also hold the customer, erase the rest, then check what is left

Same environment as the seeder (HUBSPOT_ACCESS_TOKEN, ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID). With --act it also sets
ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1 for this process only; the connector still checks the account id before any change.
Report: testbed/out/hubspot-live-hunt-report.md (no personal values beyond the invented test addresses).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from testbed.hubspot_live_seed import CASES, STATE, HS

ROOT = Path(__file__).resolve().parent
REPORT = ROOT / "out" / "hubspot-live-hunt-report.md"
KIND = {"c": "contact", "n": "note", "t": "task", "cl": "call", "e": "email", "m": "meeting"}
PLURAL = {"contact": "contacts", "note": "notes", "task": "tasks", "call": "calls", "email": "emails", "meeting": "meetings"}


def pointer(key: str, ids: dict) -> str | None:
    rid = ids.get(key)
    return f"hubspot:{KIND[key.split('_')[0]]}/{rid}" if rid else None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--act", action="store_true")
    ap.add_argument("--cases", default="priya,zoe,kiran,arjun,recycled")
    a = ap.parse_args()
    HS()  # refuses anything but the named test account
    if a.act:
        os.environ["ERASURE_DESK_HUBSPOT_SANDBOX_WRITES"] = "1"
    from app.connectors.hubspot_live import HubSpotLiveConnector

    st = json.loads(STATE.read_text())
    ids = st["ids"]
    by_ptr = {pointer(k, ids): k for k in ids}
    hs = HubSpotLiveConnector()
    lines = ["# Live HubSpot hunt (developer test account)", ""]
    totals = {"missed": 0, "wrong": 0, "gaps_found": 0}
    plans = {}

    for name in a.cases.split(","):
        case = CASES[name]
        t0 = time.time()
        try:
            hs.search_gaps = []
            found = hs.discover(case["email"], case["phone"])
            err = ("NOT SEARCHED: " + "; ".join(hs.search_gaps)) if hs.search_gaps else None
        except Exception as e:  # noqa: BLE001 - report, carry on with the next case
            found, err = [], f"{type(e).__name__}: {str(e)[:300]}"
        secs = time.time() - t0
        got = {by_ptr.get(f.pointer, "?" + f.pointer): f for f in found}
        missed = [k for k in case["must_find"] if k in ids and k not in got]
        wrong = [k for k in case["must_not"] if k in got]
        low_wrong = [k for k in case["low_only"] if k in got and got[k].confidence != "low"]
        low_missing = [k for k in case["low_only"] if k in ids and k not in got]   # a weak match that should be shown as possible
        gaps_found = [k for k in case["known_gap"] if k in got]
        unknown = [k for k in got if k.startswith("?") or k not in
                   set(case["must_find"]) | set(case["low_only"]) | set(case["known_gap"])]
        totals["missed"] += len(missed) + len(low_missing)
        totals["wrong"] += len(wrong) + len(low_wrong)
        totals["gaps_found"] += len(gaps_found)
        lines += [f"## {name}: {case['email']}", f"_{case['why']}_", "",
                  f"- discover: {len(found)} findings in {secs:.1f}s" + (f" — **ERROR** {err}" if err else ""),
                  f"- missed (must find): {len(missed)} {missed[:12]}",
                  f"- wrongly matched decoys: {wrong}",
                  f"- should be low confidence but were high: {low_wrong}",
                  f"- possible matches that should have been listed (unticked) but were not: {low_missing}",
                  f"- known gaps (not expected): found {gaps_found}, still missed "
                  f"{[k for k in case['known_gap'] if k not in got]}",
                  f"- unexpected extra findings: {unknown[:12]}", ""]
        print(f"{name}: {len(found)} found in {secs:.1f}s, missed {len(missed)}, wrong {len(wrong) + len(low_wrong)}")
        plans[name] = found

    if a.act:
        lines += ["# Acting", ""]
        hs.ensure_hold_properties()
        for name, found in plans.items():
            case = CASES[name]
            hold = name == "arjun"
            t0 = time.time()
            outcomes: dict[str, int] = {}
            # Activities go in batches of 100 (as the desk's erase does); contacts one at a time.
            batch = [(f.pointer, f.action) for f in found if f.confidence == "high" and f.record_type != "contact"
                     and not (hold and f.action == "hold")]
            try:
                for r in hs.erase_many(batch, [case["email"]], case["phone"]).values():
                    outcomes[r] = outcomes.get(r, 0) + 1
            except Exception as e:  # noqa: BLE001
                outcomes["ERROR batch " + type(e).__name__ + ": " + str(e)[:160]] = len(batch)
            for f in found:
                if f.confidence != "high" or f.record_type != "contact":
                    continue  # a person would have to tick it; the hunt never does
                try:
                    if hold and f.record_type == "contact":
                        r = hs.lock(f.pointer, case["email"], "2027-12-31")
                    else:
                        r = hs.erase(f.pointer, f.action, case["email"], case["phone"])
                except Exception as e:  # noqa: BLE001
                    r = "ERROR " + type(e).__name__ + ": " + str(e)[:160]
                outcomes[r] = outcomes.get(r, 0) + 1
            lines.append(f"- {name}: {'hold' if hold else 'erase'} in {time.time() - t0:.0f}s → {outcomes}")
            print(name, outcomes)
        print("waiting 45s for HubSpot's search index")
        time.sleep(45)
        lines += ["", "# After", ""]
        for name in plans:
            case = CASES[name]
            left = hs.leftover_scan(case["email"], case["phone"])
            left_keys = [by_ptr.get(p, p) for p in left]
            lines.append(f"- {name}: leftover scan → {left_keys[:15]}{' …' if len(left_keys) > 15 else ''}")
            survivors = []
            for k in case["must_not"]:
                if k in ids and not hs.peek(pointer(k, ids), ["hs_object_id"]):
                    survivors.append(k)
            lines.append(f"  decoys that disappeared (must be none): {survivors}")
        if "arjun" in plans:
            lines.append(f"- arjun held contact now: {hs.peek(pointer('c_arjun', ids), ['email', 'erasure_desk_hold', 'erasure_desk_hold_until'])}")

    lines = [f"Totals: missed {totals['missed']}, wrongly matched {totals['wrong']}, known gaps found anyway "
             f"{totals['gaps_found']}", ""] + lines
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines) + "\n")
    print("report:", REPORT)


if __name__ == "__main__":
    sys.exit(main())
