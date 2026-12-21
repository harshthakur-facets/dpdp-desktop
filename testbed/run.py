"""Runs the whole flow on the fake test bed, on this computer only.

    python -m testbed.run

What it does: builds ~60 invented people across the five stores, drops 22 DPO emails into a local folder, reads them,
searches, plans, lets a pretend human approve, erases, runs the timer at three future dates, writes one report per
request and checks the result against an answer key. Nothing here uses the network or any credential.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REAL_SETTINGS = ("PRAXIS_MONGO_URI", "HUBSPOT_ACCESS_TOKEN", "ERASURE_DESK_IMAP_HOST", "ERASURE_DESK_IMAP_PASSWORD",
                 "ERASURE_DESK_ALLOW_REAL_ERASE", "HUBSPOT_BASE_URL", "ERASURE_DESK_HUBSPOT_SANDBOX_WRITES")
HUMAN, DPO = "testbed-approver", "testbed-dpo"


def refuse_if_connected():
    found = [k for k in REAL_SETTINGS if os.environ.get(k)] + (["ERASURE_DESK_HUBSPOT=live"] if os.environ.get("ERASURE_DESK_HUBSPOT") == "live" else [])
    if found:
        raise SystemExit("The test bed only works on fake data and will not start while these are set: " + ", ".join(found)
                         + "\nUnset them (for example: unset " + found[0].split("=")[0] + ") and run again.")


def prepare(data_dir: Path, work_dir: Path, today: date | None = None):
    """Generates the data and returns (cases, connectors, inbox_dir). Fresh every time."""
    refuse_if_connected()
    from app import db
    from app.connectors.billing_mock import BillingMockConnector
    from app.connectors.clickup_mock import ClickUpMockConnector
    from app.connectors.hubspot_mock import HubSpotMockConnector
    from app.connectors.praxis_mongo import PraxisMongoConnector
    from app.connectors.smartlead_mock import SmartleadMockConnector
    from testbed.generate import build

    work_dir.mkdir(parents=True, exist_ok=True)
    for f in work_dir.glob("*"):
        f.unlink()
    cases = build(data_dir, today)
    db.DB_PATH = str(work_dir / "testbed.db")
    d, w = data_dir, work_dir
    connectors = [
        HubSpotMockConnector(d / "hubspot.json", w / "hubspot_state.json"),
        PraxisMongoConnector(seed=d / "praxis.json"),
        SmartleadMockConnector(d / "smartlead.json", w / "smartlead_state.json"),
        ClickUpMockConnector(d / "clickup.json", w / "clickup_state.json"),
        BillingMockConnector(d / "billing.json", w / "billing_state.json"),
    ]
    for c in connectors:
        c.reset()
    return cases, connectors, d / "inbox"


def _rid(conn, email):
    r = conn.execute("SELECT id FROM requests WHERE email = ? ORDER BY id DESC LIMIT 1", (email.lower(),)).fetchone()
    return r["id"] if r else None


from testbed import verify as V  # noqa: E402


def _check_plan(ck, cases, p, items):
    """What the search showed the reviewer, before anything was ticked."""
    ptrs = {i["pointer"] for i in items}
    own = {ptr for ptr, f in p["owned"].items() if f["kind"] == "hold"}
    if p["tick_only_owned"]:
        missing = sorted(own - ptrs)
        ck.check(not missing, f"{p['name']}: the jumping search surfaced every one of their records ({len(own)})", "; ".join(missing[:4]))
    shared = {V.key_of(x) for x in cases["shared"]}
    wrong = sorted(i["pointer"] for i in items if i["include_item"] and i["pointer"] not in own and V.key_of(i["pointer"]) not in shared)
    ck.check(not wrong, f"{p['name']}: nothing that belongs to someone else was pre-ticked", "; ".join(wrong[:4]))
    seen = sorted(set(p["never_tag"]) & ptrs)
    ck.check(not seen, f"{p['name']}: look-alike people (shared phone, address, old company) were not even tagged", "; ".join(seen[:4]))


def _write_reports(conn, out_dir: Path, today: date) -> list:
    from app import report as report_mod
    out_dir.mkdir(parents=True, exist_ok=True)
    for f in out_dir.glob("*"):
        f.unlink()
    lines = []
    for r in conn.execute("SELECT id, email, request_type, status FROM requests ORDER BY id").fetchall():
        rep = report_mod.build(conn, r["id"], today)
        slug = r["email"].split("@")[0].replace("+", "-")
        (out_dir / f"report-{r['id']:02d}-{slug}.md").write_text(report_mod.to_markdown(rep))
        c = rep["counts"]
        lines.append(f"- #{r['id']} {r['email']} ({r['request_type']}, {r['status']}): found {rep['found']}, held {c['held']}, "
                     f"deleted {c['deleted']}, redacted {c['redacted']}, by hand {c['manual']}, left alone {c['not_ticked']}")
    return lines


def run(data_dir: Path, work_dir: Path, out_dir: Path, today: date | None = None, say=print) -> dict:
    from app import db, erasure, holds, mailbox
    from app.discovery import run_discovery
    from testbed import verify as V

    today = today or date.today()
    cases, connectors, inbox = prepare(data_dir, work_dir, today)
    ck = V.Checker()
    timeline: list[str] = []
    before = V.snapshot(connectors)
    lists_before = V.lists_of(connectors)
    say(f"Fake data: {len(before)} records across {len(connectors)} stores, {len(cases['mails'])} emails in the inbox.")

    # 1. The mailbox is read and every email takes the automatic path.
    counts = mailbox.poll_once(mailbox.FolderInbox(inbox), connectors)
    say(f"Mailbox read: {counts}")
    with db.connect() as conn:
        for m in cases["mails"]:
            rid = _rid(conn, m["sender"].split("+")[0] if False else m["sender"])
            if m["expect"] == "ignored_auto_or_no_sender":
                ck.check(rid is None, f"auto-reply {m['file']} was ignored and created no request")
                continue
            row = conn.execute("SELECT * FROM inbox_seen WHERE message_id = ?", (f"<{m['file']}@testbed>",)).fetchone()
            ck.check(row is not None and row["outcome"] == m["expect"], f"email {m['file']} ended as '{m['expect']}'",
                     f"got {row['outcome'] if row else 'nothing'}")
        ck.check(conn.execute("SELECT COUNT(*) FROM manifest_items").fetchone()[0] > 0, "searching found records")
        # nothing may be deleted before a human approves
        mid = V.snapshot(connectors)
        ck.check(mid == before, "after reading and searching, nothing in any store has changed (no approval yet)")

        # 2. A person handles what the tool flagged, then gives the final approval. One request at a time.
        approved, errors, guard_blocked = {}, {}, []
        close_blocked, task_errors = [], []
        for p in cases["personas"]:
            if not p["approve"]:
                continue
            rid = _rid(conn, p["email"])
            if rid is None:
                errors[p["key"]] = "no request was created"
                continue
            try:
                req = db.get_request(conn, rid)
                if req["status"] == "received":
                    erasure.verify_identity(conn, rid, DPO, "testbed: confirmed by a person")
                if p.get("alias"):
                    db.add_alias(conn, rid, p["alias"]["value"], p["alias"]["proof"], DPO)
                    run_discovery(conn, rid, DPO, connectors)
                items = conn.execute("SELECT id, pointer, confidence, include_item FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
                _check_plan(ck, cases, p, items)
                if p["tick_only_owned"]:     # a reviewer who knows the truth ticks exactly this person's records
                    own = {ptr for ptr, f in p["owned"].items() if f["kind"] == "hold"}
                    ticked = [i["id"] for i in items if i["pointer"] in own]
                else:
                    ticked = [i["id"] for i in items if i["include_item"] or p["tick_low"]]
                email_ = db.get_request(conn, rid)["email"]
                g = erasure.guard_status(conn, rid)
                low = any(i["confidence"] == "low" and i["id"] in ticked for i in items)
                extra = {}
                if g["weak_identity"] or low or g["gaps"] or len(ticked) > erasure.BULK_LIMIT:
                    try:   # the guardrail must refuse a bare approval
                        erasure.approve(conn, rid, HUMAN, "mailbox-bot", typed_email=email_, include_ids=ticked, confirm_count=len(ticked))
                        guard_blocked.append((p["key"], False))
                    except erasure.StepError:
                        guard_blocked.append((p["key"], True))
                    extra = {"reason": "testbed: called the person back on the number on file", "ack_gaps": True,
                             "second_approver": "testbed-second"}
                erasure.approve(conn, rid, HUMAN, "mailbox-bot", typed_email=email_, include_ids=ticked,
                                confirm_count=len(ticked), **extra)
                erasure.erase(conn, rid, HUMAN, connectors)
                # Ad platforms: the request must not close while the manual tasks are open; a person then records each.
                from app import ad_audiences
                try:
                    erasure.close(conn, rid, HUMAN)
                    close_blocked.append((p["key"], False))
                except erasure.StepError:
                    close_blocked.append((p["key"], True))
                tasks = ad_audiences.tasks(conn, rid)
                src = [t for t in tasks if t["platform"] == ad_audiences.SOURCE]
                if not (src and src[0]["status"] == "done" and len(tasks) == 5):
                    task_errors.append(f"{p['key']}: source step not done automatically or tasks missing")
                for t in tasks:
                    if t["status"] == "open":
                        ad_audiences.complete(conn, t["id"], "testbed-marketing",
                                              "testbed: removed from the platform audience and checked its size")
                erasure.close(conn, rid, HUMAN)
                approved[p["key"]] = {"rid": rid, "email": db.get_request(conn, rid)["email"]}
            except Exception as e:
                errors[p["key"]] = f"{type(e).__name__}: {e}"
        ck.check(guard_blocked and all(b for _, b in guard_blocked),
                 f"guardrails refused a bare approval in all {len(guard_blocked)} uncertain or gapped plans until the reviewer gave a reason",
                 str([k for k, b in guard_blocked if not b]))
        ck.check(close_blocked and all(b for _, b in close_blocked),
                 f"none of the {len(close_blocked)} erased requests could close while its ad platform tasks were open",
                 str([k for k, b in close_blocked if not b]))
        ck.check(close_blocked and not task_errors, "each erasure took the person off the HubSpot source lists first and opened "
                 "one tracked task per ad platform (LinkedIn, Meta, Google, OpenAI)", "; ".join(task_errors[:3]))
        V.check_lists(ck, cases, lists_before, V.lists_of(connectors), approved)
        ck.check(not errors, f"all {sum(1 for p in cases['personas'] if p['approve'])} approved requests erased and verified cleanly",
                 "; ".join(f"{k}: {v}" for k, v in errors.items()))
        for p in cases["personas"]:
            if p["approve"] and p["key"] in approved:
                st = db.get_request(conn, approved[p["key"]]["rid"])["status"]
                ck.check(st == "closed", f"request for {p['name']} is closed", st)
        held_items = conn.execute("SELECT request_id, pointer FROM manifest_items WHERE result = 'held'").fetchall()
        tracked = {(h["request_id"], h["pointer"]) for h in conn.execute("SELECT request_id, pointer FROM holds WHERE hold_until IS NOT NULL")}
        ck.check(held_items and all((i["request_id"], i["pointer"]) in tracked for i in held_items),
                 f"every one of the {len(held_items)} held records is in the holds table with an end date (none forgotten)")
        for p in cases["personas"]:
            if not p["approve"]:
                rid = _rid(conn, p["email"])
                if rid and p["key"] == "ravi":
                    n = conn.execute("SELECT COUNT(*) FROM manifest_items WHERE request_id = ?", (rid,)).fetchone()[0]
                    ck.check(n == 0, "a name shared by five people was not followed: nothing was tagged", f"{n} tagged")
                    ev = conn.execute("SELECT detail FROM audit_events WHERE request_id = ? AND action = 'jump_ran'", (rid,)).fetchone()
                    ck.check(ev is not None and '"too_common": 1' in ev["detail"], "the plan says the name was too common to follow")
                if rid:
                    st = db.get_request(conn, rid)["status"]
                    ck.check(st in ("received", "verified", "discovered"), f"{p['name']}: request not erased (status {st})", st)
        flagged = [conn.execute("SELECT note FROM manifest_items WHERE pointer = ? AND note IS NOT NULL", (ptr,)).fetchone()
                   for ptr in cases["name_flagged"]]
        ck.check(flagged and all(flagged), "a redacted note that still names the person was flagged for a human to edit")
        # a refused request must not leave a plain-text trail either: suppression holds hashes only
        raw = json.dumps([dict(r) for r in conn.execute("SELECT * FROM suppression")])
        ck.check("@" not in raw, "the suppression list holds only hashes, no plain email addresses")

        # 3. Same moment, then the timer at three later dates.
        for label, d in (("today, before the timer", None), ("timer run today", today),
                         ("one year and a day later", today + timedelta(days=366)),
                         ("eight and a half years later", today + timedelta(days=3100))):
            if d is not None:
                holds.run_due(conn, connectors, d)
            after = V.snapshot(connectors)
            as_of = d or today - timedelta(days=1)  # before the timer nothing is deleted yet, so judge by 'nothing due'
            if d is None:
                # no deletion has run: every hold must still exist, due or not
                as_of = date.min
            V.check_state(ck, cases, before, after, conn, as_of, label)
            if label == "today, before the timer":
                from app import minimise
                if minimise.mode() == "minimal":
                    V.check_minimal(ck, cases, after, label)
                V.check_no_trace(ck, cases, after, approved, label)
                req_lines = _write_reports(conn, out_dir, today)   # the useful picture: the day of the erasure
            nheld = conn.execute("SELECT COUNT(*) FROM holds WHERE status = 'held'").fetchone()[0]
            ndel = conn.execute("SELECT COUNT(*) FROM holds WHERE status = 'deleted'").fetchone()[0]
            timeline.append(f"- {label}: {nheld} records still held, {ndel} deleted by the timer")
            if d == today + timedelta(days=3100):
                V.check_no_trace(ck, cases, after, approved, label)
                ck.check(conn.execute("SELECT COUNT(*) FROM holds WHERE status = 'held'").fetchone()[0] == 0,
                         "by the end of the timeline every hold has been deleted by the timer")

    # 5. A backup restore brings everyone back: the replay must open requests for the erased people and for nobody else.
    with db.connect() as conn:
        from app import restore
        for c in connectors:
            c.reset()
        owned = {ptr for p in cases["personas"] for ptr, f in p["owned"].items() if f["kind"] == "hold"}
        expect = {e.strip().lower() for c in connectors for rec in c.iter_records() if rec.pointer in owned
                  for e in rec.emails if "@" in e}
        res = restore.replay(conn, connectors)
        opened = {conn.execute("SELECT email FROM requests WHERE id = ?", (rid,)).fetchone()["email"] for rid in res["requests"]}
        ck.check(opened == expect, f"restore replay: reopened exactly the {len(expect)} erased addresses and nobody else",
                 f"missing {sorted(expect - opened)[:3]}, extra {sorted(opened - expect)[:3]}")
        ck.check(all(db.get_request(conn, rid)["status"] == "discovered" for rid in res["requests"]),
                 "restore replay: every reopened request waits for a person (nothing was deleted automatically)")

    lines = ["# Test bed result", "", f"Run on {today.isoformat()} with invented data. Nothing was connected to anything.", "",
             "## Requests (as on the day of the erasure, before the timer)", ""] + req_lines + ["", "## What the timer did", ""] + timeline
    passed = len(ck.results) - len(ck.failed)
    lines += ["", f"## Checks: {passed} of {len(ck.results)} passed", ""]
    lines += [("PASS  " if ok else "FAIL  ") + name + (f"  ({detail})" if detail and not ok else "") for ok, name, detail in ck.results]
    (out_dir / "SUMMARY.md").write_text("\n".join(lines) + "\n")
    say("")
    for ok, name, detail in ck.results:
        say(("  PASS  " if ok else "  FAIL  ") + name + (f"\n        -> {detail}" if detail and not ok else ""))
    say(f"\n{passed} of {len(ck.results)} checks passed. Reports are in {out_dir}")
    return {"checks": ck.results, "failed": ck.failed, "approved": approved, "out": out_dir}


def main():
    data, work, out = ROOT / "data", ROOT / "work", ROOT / "out"
    res = run(data, work, out)
    sys.exit(1 if res["failed"] else 0)


if __name__ == "__main__":
    main()
