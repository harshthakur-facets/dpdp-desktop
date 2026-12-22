"""The real HubSpot connector, end to end, against the dummy HubSpot on this computer.

    python -m testbed.hubspot_e2e                 # about 7 minutes: every case, default settings
    python -m testbed.hubspot_e2e --quick         # under a minute: skips the 650-record volume case
    python -m testbed.hubspot_e2e --chaos 0.1     # 1 answer in 10 is a 429 or a 502, on purpose
    python -m testbed.hubspot_e2e --strict-tokens # pessimistic text search: full addresses inside text do not match
    python -m testbed.hubspot_e2e --minimal-held-copy  # ERASURE_DESK_HELD_COPY=minimal: held records cut to the whitelist

What it does, for each invented person in testbed/hubspot_dummy/seed.py: opens a request, verifies it, searches HubSpot
through the real connector over real HTTP, lets a pretend human approve exactly what was pre-ticked, erases (holds the
contact, cuts the person out of shared notes and tasks), checks nothing is left, then runs the hold timer today and in
2028 so held contacts are permanently deleted. After every step it reads the dummy's own state and checks it against
the answer key, including that no other record changed at all.

It also checks the safety rails over the wire: a read-only token cannot change anything, a token from another account
is refused before any change, discovery sends no writes, every call carries the bearer token.

Nothing leaves this computer: it starts its own dummy on 127.0.0.1 and refuses to run if a real token or HubSpot
address is set in your terminal. The report goes to testbed/out/hubspot-e2e-report.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_KEYS = ("HUBSPOT_ACCESS_TOKEN", "HUBSPOT_BASE_URL", "ERASURE_DESK_HUBSPOT_SANDBOX_WRITES",
            "ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", "ERASURE_DESK_HUBSPOT_OPTOUT")
SANDBOX_PORTAL = "90000001"


def refuse_if_real() -> None:
    tok = os.environ.get("HUBSPOT_ACCESS_TOKEN", "")
    url = os.environ.get("HUBSPOT_BASE_URL", "")
    bad = []
    if tok and not tok.startswith("dummy-"):
        bad.append("HUBSPOT_ACCESS_TOKEN")
    if url and not url.startswith("http://127.0.0.1"):
        bad.append("HUBSPOT_BASE_URL")
    if bad:
        raise SystemExit("This check only talks to the local dummy HubSpot. Unset " + " and ".join(bad) + " and run again.")


class Checks:
    def __init__(self):
        self.rows: list[tuple[str, str, str]] = []  # (PASS|FAIL|LIMIT, what, detail)

    def check(self, ok: bool, what: str, detail: str = "") -> bool:
        self.rows.append(("PASS" if ok else "FAIL", what, "" if ok else detail))
        print(("  ok    " if ok else "  FAIL  ") + what + ("" if ok else f"  ({detail})"))
        return ok

    def limit(self, what: str, detail: str) -> None:
        self.rows.append(("LIMIT", what, detail))
        print(f"  limit {what}  ({detail})")

    @property
    def failed(self) -> int:
        return sum(1 for r in self.rows if r[0] == "FAIL")


def _env(url: str, token: str, writes: bool) -> None:
    os.environ["HUBSPOT_BASE_URL"] = url
    os.environ["HUBSPOT_ACCESS_TOKEN"] = token
    os.environ["ERASURE_DESK_HUBSPOT_SETTLE_SECONDS"] = "0"   # the dummy's search has no lag
    if writes:
        os.environ["ERASURE_DESK_HUBSPOT_SANDBOX_WRITES"] = "1"
        os.environ["ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID"] = SANDBOX_PORTAL
    else:
        os.environ.pop("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", None)
        os.environ.pop("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", None)


def _changed(before: dict, after: dict) -> set[str]:
    """'type/id' of every object that changed, appeared or disappeared, in either the live set or the recycling bin."""
    out = set()
    for t in set(before) | set(after):
        b, a = before.get(t, {}), after.get(t, {})
        for oid in set(b) | set(a):
            if json.dumps(b.get(oid), sort_keys=True) != json.dumps(a.get(oid), sort_keys=True):
                out.add(f"{t}/{oid}")
    return out


def run(quick: bool = False, chaos: float = 0.0, strict_tokens: bool = False, burst: int = 100,
        min_interval: float = 0.25, out_dir: Path | None = None, verbose: bool = True) -> Checks:
    refuse_if_real()
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    tmp = tempfile.TemporaryDirectory()
    from testbed.hubspot_dummy import runner
    from testbed.hubspot_dummy.seed import CASES
    from testbed.hubspot_dummy.server import DummyHubSpot
    hs = DummyHubSpot(burst_limit=burst, chaos=chaos, tokeniser="strict" if strict_tokens else "words")
    srv = runner.start(hs)
    ck = Checks()
    started = time.time()
    try:
        from app import db, erasure, holds
        from app.connectors.hubspot_live import HubSpotLiveConnector
        from app.discovery import run_discovery
        db.DB_PATH = str(Path(tmp.name) / "e2e.db")
        conn = db.connect()

        def live():
            return HubSpotLiveConnector(min_interval=min_interval)

        def objs():
            return hs.snapshot()["objects"]

        print(f"Dummy HubSpot at {srv.url} (chaos {chaos}, tokeniser {hs.tok.mode}, burst {burst}/10s)")

        # --- 1. Safety rails over the wire -------------------------------------------------------------------------
        print("\nSafety rails")
        _env(srv.url, "dummy-sandbox-full", writes=False)
        before = objs()
        n_log = len(hs.log)
        found = live().discover(CASES["asha"]["email"], CASES["asha"]["phone"])
        calls = hs.log[n_log:]
        ck.check(bool(found), "discovery works over HTTP with a sandbox token")
        ck.check(all(c["auth"] == "Bearer " for c in calls), "every call carried a bearer token")
        writes = [c for c in calls if c["method"] in ("PATCH", "PUT", "DELETE")
                  or (c["method"] == "POST" and not c["path"].endswith(("/search", "/batch/read")))]
        ck.check(not writes, "discovery sent no write of any kind", str(writes[:2]))
        c = live()
        try:
            c.erase("hubspot:contact/101", "delete", CASES["asha"]["email"], None)
            ck.check(False, "with the write switch off, a delete is refused", "it went through")
        except PermissionError:
            ck.check(True, "with the write switch off, a delete is refused")
        _env(srv.url, "dummy-production", writes=True)
        try:
            live().erase("hubspot:contact/101", "delete", CASES["asha"]["email"], None)
            ck.check(False, "a token from another HubSpot account is refused before any change", "it went through")
        except PermissionError:
            ck.check(True, "a token from another HubSpot account is refused before any change")
        _env(srv.url, "dummy-sandbox-readonly", writes=True)
        try:
            live().lock("hubspot:contact/101", CASES["asha"]["email"], "2027-12-31")
            ck.check(False, "a read-only token cannot change anything (HubSpot answers 403)", "it went through")
        except Exception as e:
            ck.check("403" in str(e) and "scopes" in str(e), "a read-only token cannot change anything (HubSpot answers 403)", str(e))
        ck.check(not _changed(before, objs()), "after all of that, nothing in HubSpot changed")
        _env(srv.url, "not-a-token", writes=False)
        try:
            live().discover("a@example.com")
            ck.check(False, "a wrong token gives a clear error", "no error")
        except Exception as e:
            ck.check("401" in str(e) and "not-a-token" not in str(e), "a wrong token gives a clear error that does not show it", str(e))

        # --- 2. Each person, through the whole flow ---------------------------------------------------------------
        _env(srv.url, "dummy-sandbox-full", writes=True)
        expect = {  # what may change in HubSpot for each request (the answer key), beyond the person's own contact
            "asha": {"contact": "101", "redacted": {"notes/3001", "tasks/3002"}},
            "meera": {"contact": "104", "redacted": set()},
            "farid": {"contact": "106", "redacted": set()},
            "kiran": {"contact": "105", "redacted": {f"notes/{20000 + n}" for n in range(130)}},
        }
        order = ["asha", "meera", "farid"] + ([] if quick else ["kiran"])
        rids = {}
        for who in order:
            case = CASES[who]
            print(f"\n{who}: {case['why']}")
            before = objs()
            t0 = time.time()
            rid = db.create_request(conn, case["email"], case.get("phone"), "dashboard", "erasure", "e2e")
            erasure.verify_identity(conn, rid, "e2e", "replied from the same address")
            try:
                run_discovery(conn, rid, "e2e", [live()])
            except Exception as e:
                ck.check(False, f"{who}: search finished", f"{type(e).__name__}: {e}")
                continue
            items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
            ptrs = {i["pointer"]: dict(i) for i in items}
            ticked = [i["id"] for i in items if i["confidence"] != "low"]   # the reviewer unticks the weak ones
            cid = expect[who]["contact"]
            ck.check(f"hubspot:contact/{cid}" in ptrs and ptrs[f"hubspot:contact/{cid}"]["include_item"] == 1,
                     f"{who}: their contact was found and pre-ticked", ", ".join(sorted(ptrs))[:200])
            if who == "asha":
                want = {"hubspot:call/2001", "hubspot:call/2002", "hubspot:email/2101", "hubspot:meeting/2201",
                        "hubspot:task/2301", "hubspot:note/3000", "hubspot:note/3001", "hubspot:task/3002"}
                ck.check(want <= set(ptrs), "asha: every linked call, email, meeting, task and note, plus the company note "
                         "and owner task quoting her address, was found", ", ".join(sorted(want - set(ptrs))))
                ck.check(ptrs.get("hubspot:note/3001", {}).get("action") == "redact" and
                         ptrs.get("hubspot:task/3002", {}).get("action") == "redact",
                         "asha: the company note and owner task are planned as redact, not delete")
                low = ptrs.get("hubspot:contact/102")
                ck.check(low is not None and low["confidence"] == "low" and low["include_item"] == 1,
                         "asha: Bhavin (same phone) is shown as a weak match, ticked until the reviewer unticks him")
                ck.check("hubspot:note/3003" not in ptrs, "asha: Dina's note that names 'Asha' without her address is not touched")
                ck.check(not any(p.startswith(("hubspot:compan", "hubspot:deal")) for p in ptrs),
                         "asha: the company and deal records are not in the plan (company data)")
            if who == "kiran":
                n_calls = sum(1 for p in ptrs if p.startswith("hubspot:call/"))
                n_notes = sum(1 for p in ptrs if p.startswith("hubspot:note/"))
                ck.check(n_calls == 520, "kiran: all 520 calls found (association paging past 500)", f"{n_calls}")
                ck.check(n_notes == 130, "kiran: all 130 notes quoting the address found (search paging past 100)", f"{n_notes}")
            try:
                erasure.approve(conn, rid, "priya", "e2e", case["email"], include_ids=ticked, confirm_count=len(ticked),
                                ack_gaps=True, second_approver="arun", reason="checked with the requester by phone")
                counts = erasure.erase(conn, rid, "bot", [live()])
            except Exception as e:
                ck.check(False, f"{who}: erase and verify passed", f"{type(e).__name__}: {e}")
                continue
            ck.check(db.get_request(conn, rid)["status"] == "erased", f"{who}: erase ran and the re-check found nothing left "
                     f"({', '.join(f'{k} {v}' for k, v in sorted(counts.items()))})")
            after = objs()
            from app import vault as _vault
            held_rows = {r["pointer"]: r for r in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,))}
            h = held_rows.get(f"hubspot:contact/{cid}")
            copy = _vault.get(conn, h["vault_copy_id"]) if h is not None and h["vault_copy_id"] else {}
            ck.check(cid not in after["contacts"] and h is not None and h["kept_in"] == "vault"
                     and case["email"].lower() in ((copy.get("record") or {}).get("email", "") + ";"
                                                   + ((copy.get("record") or {}).get("hs_additional_emails") or "")).lower(),
                     f"{who}: contact moved to the vault (encrypted copy decrypts, whole record) and permanently deleted "
                     "from HubSpot", str(sorted((copy.get("record") or {}).keys()))[:120])
            ck.check(all(r["kept_in"] == "vault" for r in held_rows.values()),
                     f"{who}: every held record is in the vault, none left in HubSpot",
                     ", ".join(p for p, r in held_rows.items() if r["kept_in"] != "vault"))
            from app import ad_audiences
            open_tasks = {t["platform"] for t in ad_audiences.tasks(conn, rid) if t["status"] == "open"}
            ck.check("hubspot_optout" not in open_tasks, f"{who}: no email opt-out task: the contact itself is gone",
                     str(sorted(open_tasks)))
            from app.connectors.hubspot_live import PLURAL as _PL
            moved = {("contacts" if k == "contact" else _PL[k]) + "/" + i
                     for k, i in (p.split(":", 1)[1].split("/", 1) for p in held_rows)}
            allowed = {f"contacts/{cid}"} | expect[who]["redacted"] | moved
            stray = _changed(before, after) - allowed
            ck.check(not stray, f"{who}: no other record in HubSpot changed", ", ".join(sorted(stray))[:200])
            for ref in sorted(expect[who]["redacted"])[:3]:
                t, i = ref.split("/")
                text = json.dumps(after[t][i]["properties"])
                ck.check(case["email"] not in text.lower() and "[redacted]" in text,
                         f"{who}: {ref} no longer contains the address, the rest of it is kept", text[:160])
            if who == "asha":
                note = after["notes"]["3001"]["properties"]["hs_note_body"]
                ck.check("98000 00101" not in note and "Q1 wedge" in note,
                         "asha: her phone is also cut from the company note; the company's own text stays", note[:200])
                manual = [r for r in conn.execute("SELECT pointer, result FROM manifest_items WHERE request_id = ? "
                                                  "AND result = 'manual_task'", (rid,))]
                ck.limit("asha: linked calls, emails, meetings, tasks and notes are 'manual_task' at hold time",
                         f"{len(manual)} records: HubSpot cannot tag them as held, and the hold timer does not track them. "
                         "The contact's permanent delete takes them out later (see below)")
            print(f"  ({time.time() - t0:.0f}s, {len(hs.log)} HubSpot calls so far, {hs.throttled} rate-limited)")
            rids[who] = rid

        # --- 3. Old lead: already in the recycling bin -------------------------------------------------------------
        print("\nold: " + CASES["old"]["why"])
        rid = db.create_request(conn, CASES["old"]["email"], None, "dashboard", "erasure", "e2e")
        erasure.verify_identity(conn, rid, "e2e", "replied from the same address")
        run_discovery(conn, rid, "e2e", [live()])
        n = conn.execute("SELECT COUNT(*) FROM manifest_items WHERE request_id = ?", (rid,)).fetchone()[0]
        ck.check(n == 0, "old: search finds nothing (archived records are invisible to search)", str(n))
        ck.limit("old: the recycling bin is a blind spot", "contact 107 is still restorable in HubSpot for up to 90 days "
                 "and no search or re-check can see it; a person must check the recycling bin by hand")

        # --- 4. The hold timer ---------------------------------------------------------------------------------------
        print("\nHold timer")
        before = objs()
        n_due_today = conn.execute("SELECT COUNT(*) FROM holds WHERE status = 'held' AND hold_until <= ?", (date.today().isoformat(),)).fetchone()[0]
        n_due_2028 = conn.execute("SELECT COUNT(*) FROM holds WHERE status = 'held' AND hold_until > ? AND hold_until <= '2028-01-01'",
                                  (date.today().isoformat(),)).fetchone()[0]
        today = holds.run_due(conn, [live()], date.today())
        mid = objs()
        later = holds.run_due(conn, [live()], date(2028, 1, 1))
        after = objs()
        due_now = [w for w in order if w != "meera"]
        # every held record is tracked: contacts AND the activities HubSpot cannot lock; the timer deletes them all on their date
        ck.check(today["deleted"] == n_due_today and n_due_today >= len(due_now),
                 f"today: all {n_due_today} held records past their year (contacts and activities) are deleted", str(today))
        ck.check(later["deleted"] == n_due_2028 and n_due_2028 >= 1,
                 f"in 2028: the {n_due_2028} records held from Nov 2026 (Meera's contact and note) are deleted", str(later))
        for who in order:
            cid = expect[who]["contact"]
            gone = cid not in after["contacts"]
            ck.check(gone, f"{who}: contact {cid} is permanently gone (not in the recycling bin either)")
            if who == "farid":  # the request came from his SECOND address; HubSpot blocklists the main one
                ck.check("farid@kestrel.example.com" in hs.blocklist, "farid: his main address is on HubSpot's blocklist")
                ck.limit("farid: his second address is not on HubSpot's blocklist", "the dummy assumes HubSpot blocklists only "
                         "the main address; the Desk's own suppression list still holds a hash of both, so its importers skip "
                         "him, but anything else that writes to HubSpot (forms, Outrider, CSV imports) could re-create him")
            else:
                ck.check(CASES[who]["email"] in hs.blocklist,
                         f"{who}: the address is on HubSpot's blocklist so it is not re-created by an import")
        if "asha" in order:
            orphans = [f"{t}/{i}" for t, i in (("calls", "2001"), ("calls", "2002"), ("tasks", "2301"))
                       if i in after[t] and not after[t][i]["archived"]]
            ck.check(not orphans, "asha: her calls and task did not survive the permanent delete unlinked", ", ".join(orphans))
            binned = [f"{t}/{i}" for t, i in (("calls", "2001"), ("calls", "2002"), ("tasks", "2301"))
                      if i in after[t] and after[t][i]["archived"]]
            if binned:
                ck.limit("asha: her calls and task sit in the recycling bin", f"{', '.join(binned)}: HubSpot empties it "
                         "after up to 90 days; there is no API to empty it sooner")
            gone_with = [f"{t}/{i}" for t, i in (("notes", "3000"), ("emails", "2101"), ("meetings", "2201"))
                         if i not in after[t] or after[t][i]["archived"]]
            ck.check(len(gone_with) == 3, "asha: her linked note, email and meeting are out of HubSpot (moved to the vault "
                     "before the contact)", ", ".join(gone_with))
            ck.check("3001" in after["notes"] and "7001" in after["companies"] and "8001" in after["deals"],
                     "asha: the company, its (redacted) note and the deal are still there")
        allowed = {f"contacts/{expect[w]['contact']}" for w in order}
        allowed |= {f"{t}/{i}" for (t, i) in [("calls", "2001"), ("calls", "2002"), ("tasks", "2301"), ("notes", "3000"),
                                              ("emails", "2101"), ("meetings", "2201"), ("notes", "30" + "04"), ("calls", "2004")]}
        allowed |= {f"calls/{10000 + n}" for n in range(520)}
        stray = _changed(before, after) - allowed
        ck.check(not stray, "the timer changed nothing that did not belong to these people", ", ".join(sorted(stray))[:200])
        ck.check(not any(f"contacts/{x}" in _changed(before, after) for x in ("102", "103")),
                 "Bhavin and Dina are untouched from start to finish")
        for who in order:
            left = live().leftover_scan(CASES[who]["email"], CASES[who].get("phone"))
            left = [p for p in left if p != "hubspot:contact/102"]  # Bhavin shares the phone, and is someone else
            ck.check(not left, f"{who}: a final wide scan finds nothing", ", ".join(left[:5]))
        del mid

        # --- 5. Rate limits and errors ----------------------------------------------------------------------------
        ck.check(True, f"the run made {len(hs.log)} HubSpot calls; {hs.throttled} were answered 429 or 502 and retried")
        ck.limit("rate limits are modelled, not measured", "the dummy uses HubSpot's published figures (100 calls per 10 "
                 "seconds for a Free/Starter private app, 5 searches a second); the real limits depend on the plan and are "
                 "shared with every other app on the account")
    finally:
        srv.stop()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        tmp.cleanup()
    elapsed = time.time() - started
    _report(ck, out_dir or ROOT / "out", chaos, strict_tokens, quick, elapsed, len(hs.log), hs.throttled)
    return ck


def run_minimal(min_interval: float = 0.25, out_dir: Path | None = None) -> Checks:
    """ERASURE_DESK_HELD_COPY=minimal through the real connector: held HubSpot records are cut down to the whitelist in
    app/minimise.py, the same rule the mock connectors follow. Asha (linked calls, email, meeting, task, note, plus shared
    company records) and Farid (found by his secondary address) go through erase and the hold timer."""
    refuse_if_real()
    saved = {k: os.environ.get(k) for k in ENV_KEYS + ("ERASURE_DESK_HELD_COPY",)}
    tmp = tempfile.TemporaryDirectory()
    from testbed.hubspot_dummy import runner
    from testbed.hubspot_dummy.seed import CASES
    from testbed.hubspot_dummy.server import DummyHubSpot
    hs = DummyHubSpot()
    srv = runner.start(hs)
    ck = Checks()
    started = time.time()
    try:
        from app import db, erasure, holds
        from app.connectors.hubspot_live import HubSpotLiveConnector
        from app.connectors.praxis_mongo import pseudonym
        from app.discovery import run_discovery
        db.DB_PATH = str(Path(tmp.name) / "e2e-minimal.db")
        conn = db.connect()
        _env(srv.url, "dummy-sandbox-full", writes=True)
        os.environ["ERASURE_DESK_HELD_COPY"] = "minimal"
        print(f"Dummy HubSpot at {srv.url}, held copies: minimal")
        live = lambda: HubSpotLiveConnector(min_interval=min_interval)  # noqa: E731
        objs = lambda: hs.snapshot()["objects"]  # noqa: E731
        system = {"hs_object_id", "createdate", "lastmodifieddate", "hs_lastmodifieddate", "hs_searchable_calculated_phone_number"}
        contact_keep = system | {"hs_email_optout", "erasure_desk_hold", "erasure_desk_hold_until", "erasure_desk_email_hash"}
        cases = {"asha": ("101", {"calls/2001", "calls/2002", "emails/2101", "meetings/2201", "tasks/2301", "notes/3000"},
                          {"notes/3001", "tasks/3002"}),
                 "farid": ("106", {"calls/2004"}, set())}
        start = objs()
        for who, (cid, owned, redacted) in cases.items():
            case = CASES[who]
            print(f"\n{who}: {case['why']}")
            before = objs()
            rid = db.create_request(conn, case["email"], case.get("phone"), "dashboard", "erasure", "e2e")
            erasure.verify_identity(conn, rid, "e2e", "replied from the same address")
            run_discovery(conn, rid, "e2e", [live()])
            items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
            ticked = [i["id"] for i in items if i["confidence"] != "low"]   # the reviewer unticks the weak ones
            try:
                erasure.approve(conn, rid, "priya", "e2e", case["email"], include_ids=ticked, confirm_count=len(ticked),
                                ack_gaps=True, second_approver="arun", reason="checked with the requester by phone")
                counts = erasure.erase(conn, rid, "bot", [live()])
            except Exception as e:
                ck.check(False, f"{who}: erase and verify passed", f"{type(e).__name__}: {e}")
                continue
            ck.check(db.get_request(conn, rid)["status"] == "erased",
                     f"{who}: erase ran and the re-check found nothing left ({', '.join(f'{k} {v}' for k, v in sorted(counts.items()))})")
            after = objs()
            from app import vault as _vault
            held_rows = {r["pointer"]: r for r in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,))}
            hc = held_rows.get(f"hubspot:contact/{cid}")
            props = _vault.get(conn, hc["vault_copy_id"])["record"] if hc is not None and hc["vault_copy_id"] else {}
            props = {k: v for k, v in props.items() if v not in (None, "")}
            extra = sorted(set(props) - contact_keep)
            ck.check(cid not in after["contacts"], f"{who}: the contact is gone from HubSpot (moved to the vault)")
            ck.check(props and not extra, f"{who}: the vault copy of the contact keeps only its id, dates and the email hash",
                     ", ".join(extra))
            main = (before["contacts"][cid]["properties"].get("email") or "").lower()
            ck.check(props.get("erasure_desk_email_hash") == pseudonym(main) and "@" not in json.dumps(props),
                     f"{who}: no address is in the vault copy, only a keyed hash of the main one", str(props)[:160])
            bad = []
            for ref in sorted(owned):
                t, i = ref.split("/")
                hr = held_rows.get(f"hubspot:{t[:-1]}/{i}")
                rec = _vault.get(conn, hr["vault_copy_id"])["record"] if hr is not None and hr["vault_copy_id"] else {"missing": 1}
                left = {k: v for k, v in rec.items() if v not in (None, "") and k not in system}
                if set(left) - {"hs_timestamp"}:
                    bad.append(f"{ref}: {sorted(left)}")
                if i in after[t] and not after[t][i].get("archived"):
                    bad.append(f"{ref}: still in HubSpot")
            ck.check(not bad, f"{who}: each linked activity is removed from HubSpot and its vault copy keeps only its date",
                     "; ".join(bad[:3]))
            want = {f"hubspot:contact/{cid}"} | {f"hubspot:{t[:-1]}/{i}" for t, i in (r.split("/") for r in owned)}
            ck.check(want <= set(held_rows), f"{who}: the contact and its {len(owned)} activities are held and tracked by the timer",
                     ", ".join(sorted(want - set(held_rows))))
            for ref in sorted(redacted):
                t, i = ref.split("/")
                text = json.dumps(after[t][i]["properties"])
                ck.check(case["email"] not in text.lower() and "[redacted]" in text,
                         f"{who}: shared {ref} lost only the address (redact, not cut)", text[:160])
            stray = _changed(before, after) - {f"contacts/{cid}"} - owned - redacted
            ck.check(not stray, f"{who}: no other record in HubSpot changed", ", ".join(sorted(stray))[:200])
        ck.check(not _changed(start, objs()) & {"contacts/102", "contacts/103"}, "Bhavin and Dina are untouched")
        # The hold timer: everything here is past its year, so it is all deleted.
        out = holds.run_due(conn, [live()], date(2028, 1, 1))
        left = conn.execute("SELECT COUNT(*) FROM vault_copies WHERE ciphertext IS NOT NULL").fetchone()[0]
        ck.check(left == 0 and out["deleted"] > 0, f"hold timer: every vault copy is destroyed on its date "
                 f"({out['deleted']} held records)", f"{left} left")
        ck.limit("minimal mode is checked against the dummy only", "real HubSpot has far more properties (and may refuse to "
                 "clear some, such as hs_additional_emails): try it on the sandbox before relying on it")
    finally:
        srv.stop()
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        tmp.cleanup()
    out_p = out_dir or ROOT / "out"
    out_p.mkdir(parents=True, exist_ok=True)
    p = sum(1 for r in ck.rows if r[0] == "PASS")
    lines = ["# HubSpot connector, minimal held copies, against the dummy HubSpot", "",
             f"{len(hs.log)} HTTP calls in {time.time() - started:.0f}s. **{p} passed, {ck.failed} failed.**", "",
             "| Result | Check | Detail |", "| --- | --- | --- |"] + [f"| {r} | {w} | {d.replace('|', '/')} |" for r, w, d in ck.rows]
    (out_p / "hubspot-e2e-minimal-report.md").write_text("\n".join(lines) + "\n")
    print(f"\n{p} passed, {ck.failed} failed. Report: {out_p / 'hubspot-e2e-minimal-report.md'}")
    return ck


def _report(ck: Checks, out: Path, chaos, strict, quick, secs, calls, throttled) -> None:
    out.mkdir(parents=True, exist_ok=True)
    p = sum(1 for r in ck.rows if r[0] == "PASS")
    lines = [f"# HubSpot connector, end to end against the dummy HubSpot ({date.today().isoformat()})", "",
             f"Settings: chaos {chaos}, tokeniser {'strict' if strict else 'words'}, {'quick' if quick else 'all cases'}. "
             f"{calls} HTTP calls in {secs:.0f}s, {throttled} answered 429 or 502 and retried.", "",
             f"**{p} passed, {ck.failed} failed, {sum(1 for r in ck.rows if r[0] == 'LIMIT')} known limits.**", "",
             "All data is invented. This is a model of HubSpot, not HubSpot: see the README section \"Dummy HubSpot\".", "",
             "| Result | Check | Detail |", "| --- | --- | --- |"]
    for r, what, detail in ck.rows:
        lines.append(f"| {r} | {what} | {detail.replace('|', '/')} |")
    (out / "hubspot-e2e-report.md").write_text("\n".join(lines) + "\n")
    print(f"\n{p} passed, {ck.failed} failed. Report: {out / 'hubspot-e2e-report.md'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--quick", action="store_true", help="skip the 650-record volume case")
    ap.add_argument("--chaos", type=float, default=0.0, help="share of answers turned into 429 or 502, 0 to 0.5")
    ap.add_argument("--strict-tokens", action="store_true", help="pessimistic text search")
    ap.add_argument("--burst", type=int, default=100, help="calls per 10 seconds the dummy allows per token")
    ap.add_argument("--minimal-held-copy", action="store_true", help="check ERASURE_DESK_HELD_COPY=minimal instead")
    a = ap.parse_args()
    if a.minimal_held_copy:
        sys.exit(1 if run_minimal().failed else 0)
    ck = run(quick=a.quick, chaos=a.chaos, strict_tokens=a.strict_tokens, burst=a.burst)
    sys.exit(1 if ck.failed else 0)


if __name__ == "__main__":
    main()
