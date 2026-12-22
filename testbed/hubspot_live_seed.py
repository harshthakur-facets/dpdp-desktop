"""Seed a large, deliberately hard-to-hunt set of INVENTED people into a HubSpot developer TEST account.

    python -m testbed.hubspot_live_seed            # fetch text datasets (cached), then seed; safe to run again
    python -m testbed.hubspot_live_seed --wipe     # archive every record this script created
    python -m testbed.hubspot_live_seed --refresh  # after a hunt: reset to the seeded state (re-creates what was erased)
    python -m testbed.hubspot_live_seed --dry-run  # build the data and print counts, no HubSpot calls

Needs, in your terminal (never in a file in the repo):
    HUBSPOT_ACCESS_TOKEN                     a private-app token of the TEST account
    ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID   that test account's id; the script refuses any other account, and any
                                             account HubSpot does not report as a developer test account or sandbox

Every person is invented. Emails use reserved example.* domains, phones are in an unallocated +91 90000 / 98000 block.
Free text (notes, calls, emails, tasks) comes from two openly licensed SYNTHETIC datasets, with any names in it replaced:
  * sutro/synthetic-customer-support-dialogues-20k (MIT)      https://huggingface.co/datasets/sutro/synthetic-customer-support-dialogues-20k
  * cngchis/Support-Ticket-Router-12K-Cleaned      (Apache-2.0) https://huggingface.co/datasets/cngchis/Support-Ticket-Router-12K-Cleaned
Names come from Faker (MIT) in several locales, so there are accents, Devanagari, Japanese and duplicate names.
Rows are fetched through Hugging Face's datasets-server and cached in testbed/data/ (gitignored); nothing large is committed.

CASES below is the answer key: what a search for each target MUST find, what it must NOT touch, and what is a known limit.
testbed/hubspot_live_hunt.py reads it. Created record ids go to testbed/out/hubspot_live_seed_state.json (gitignored), so a
second run only creates what is missing.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STATE = ROOT / "out" / "hubspot_live_seed_state.json"
BASE = "https://api.hubapi.com"
TS_OLD = "2025-06-10T09:00:00.000Z"
TS_RECENT = "2026-11-20T09:00:00.000Z"

# HubSpot-defined association type ids, engagement -> contact
ASSOC = {"notes": 202, "tasks": 204, "calls": 194, "emails": 198, "meetings": 200}
TEXT_PROP = {"notes": "hs_note_body", "tasks": "hs_task_body", "calls": "hs_call_body", "emails": "hs_email_text",
             "meetings": "hs_meeting_body"}

# ------------------------------------------------------------------------------------------------------------------
# Answer key. Keys are seed keys; the hunt maps them to HubSpot ids through the state file.
#   must_find   the search must return these (any confidence)
#   low_only    may be returned, but only as low confidence (could be someone else)
#   must_not    must never be returned, and must still exist unchanged after the erase
#   known_gap   personal data the connector is not expected to find today; reported, not failed
CASES = {
    "priya": {
        "email": "priya.nair@example.com", "phone": "+91 98000 00222",
        "why": "secondary emails, a duplicate record, lookalike addresses, same-name strangers, phone in other formats, "
               "the address in upper case / mailto links / unlinked notes and tasks",
        "must_find": ["c_priya", "n_priya_1", "n_priya_2", "n_priya_3", "t_priya_1", "t_priya_2",
                      "cl_priya_1", "cl_priya_2", "e_priya_1", "m_priya_1",
                      "n_priya_upper", "n_priya_mailto", "n_priya_reply", "t_priya_body",
                      "cl_priya_body", "m_priya_body"],
        "low_only": ["c_ravi_samephone", "c_priya_dup", "c_priya_plus", "e_priya_body", "n_priya_phone", "n_priya_obfuscated"],
        "must_not": ["c_dec_co", "c_dec_nodot", "c_dec_2", "c_dec_au", "c_dec_swap", "c_dec_samename", "c_dec_xprefix",
                     "c_kavya_offbyone", "n_dec_au", "n_dec_co", "n_dec_nodot", "n_dec_samename"],
        "known_gap": [],
    },
    "zoe": {
        "email": "zoe.nunez@example.com", "phone": None,
        "why": "accented name, a plain-ASCII namesake who is someone else, a note naming her without any address",
        "must_find": ["c_zoe", "n_zoe_1"],
        "low_only": ["n_zoe_nameonly"],
        "must_not": ["c_zoe_ascii", "n_zoe_ascii"],
        "known_gap": [],
    },
    "kiran": {
        "email": "kiran.heavy@example.com", "phone": "+91 98000 00333",
        "why": "volume: 150 linked notes, 120 tasks, 60 calls and 130 unlinked notes quoting the address (paging, rate limits)",
        "must_find": ["c_kiran"] + [f"n_kiran_{i}" for i in range(150)] + [f"t_kiran_{i}" for i in range(120)]
                     + [f"cl_kiran_{i}" for i in range(60)] + [f"n_kiran_quote_{i}" for i in range(130)],
        "low_only": [],
        "must_not": [],
        "known_gap": [],
    },
    "arjun": {
        "email": "arjun.customer@example.com", "phone": "+91 98000 00444",
        "why": "a paying customer: the contact should be HELD (lock), not deleted",
        "must_find": ["c_arjun", "n_arjun_1"],
        "low_only": [],
        "must_not": [],
        "known_gap": [],
    },
    "recycled": {
        "email": "old.lead2@example.com", "phone": None,
        "why": "already deleted to HubSpot's recycling bin before the request: search cannot see it",
        "must_find": [],
        "low_only": [],
        "must_not": [],
        "known_gap": ["c_recycled", "n_recycled"],
    },
}
ARCHIVE_AFTER_SEED = ["c_recycled", "n_recycled"]


# ------------------------------------------------------------------------------------------------------------------
# Datasets
def _fetch_rows(dataset: str, n: int, split: str = "train") -> list[dict]:
    cache = DATA / (dataset.replace("/", "__") + f"_{split}_{n}.json")
    if cache.exists():
        return json.loads(cache.read_text())
    rows, off = [], 0
    with httpx.Client(timeout=60) as c:
        while len(rows) < n:
            r = c.get("https://datasets-server.huggingface.co/rows",
                      params={"dataset": dataset, "config": "default", "split": split, "offset": off, "length": 100})
            r.raise_for_status()
            got = [x["row"] for x in r.json().get("rows", [])]
            if not got:
                break
            rows += got
            off += 100
    DATA.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(rows[:n]))
    return rows[:n]


def load_texts() -> tuple[list[str], list[str]]:
    dialogues = []
    for row in _fetch_rows("sutro/synthetic-customer-support-dialogues-20k", 600):
        turns = row.get("new_customer_support_dialogue") or []
        if isinstance(turns, str):
            turns = [turns]
        # keep the cleaned dialogue (the dataset's own PII-stripped rewrite); speaker labels only
        text = " ".join(t.split(":", 1)[-1].strip() for t in turns[:4])
        if text:
            dialogues.append(text[:900])
    tickets = [r["text"] for r in _fetch_rows("cngchis/Support-Ticket-Router-12K-Cleaned", 600) if r.get("text")]
    # the datasets are synthetic, but any address or number in them would confuse the answer key: scrub them
    return [_scrub(x) for x in dialogues], [_scrub(x) for x in tickets]


def _scrub(text: str) -> str:
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "support@example.invalid", text)
    return re.sub(r"\+?\d[\d ()-]{8,}\d", "[number]", text)


# ------------------------------------------------------------------------------------------------------------------
# Building the records (pure: no HubSpot calls)
def build(dialogues: list[str], tickets: list[str], fillers: int = 300):
    from faker import Faker

    rnd = random.Random(2026)
    fake = Faker(["en_IN", "hi_IN", "en_US", "es_ES", "de_DE", "ja_JP", "fr_FR"])
    Faker.seed(2026)
    contacts: dict[str, dict] = {}
    eng: list[tuple[str, str, dict, list[str]]] = []  # (key, type, properties, [contact keys])

    def dlg():
        return rnd.choice(dialogues)

    def tkt():
        return rnd.choice(tickets)

    from datetime import datetime, timedelta

    def e(key, typ, text, links=(), ts=TS_OLD, **extra):
        # every record gets its own timestamp (base date + n seconds): HubSpot's batch create does not promise to answer
        # in input order, so the seeder maps answers back to keys by this timestamp
        stamp = datetime.fromisoformat(ts.replace("Z", "+00:00")) + timedelta(seconds=len(eng))
        props = {"hs_timestamp": stamp.strftime("%Y-%m-%dT%H:%M:%S.000Z"), TEXT_PROP[typ]: text, **extra}
        if typ == "tasks":
            props.setdefault("hs_task_subject", tkt()[:120])
            props.setdefault("hs_task_status", rnd.choice(["COMPLETED", "NOT_STARTED"]))
        if typ == "calls":
            props.setdefault("hs_call_title", "Call")
        if typ == "emails":
            props.setdefault("hs_email_subject", "Re: " + tkt()[:60])
            props.setdefault("hs_email_direction", "INCOMING_EMAIL")
        if typ == "meetings":
            props.setdefault("hs_meeting_title", "Meeting")
        eng.append((key, typ, props, list(links)))

    def c(key, email, first, last, **p):
        contacts[key] = {"email": email, "firstname": first, "lastname": last, **p}

    # --- Priya: the hard case -----------------------------------------------------------------------------------
    c("c_priya", "priya.nair@example.com", "Priya", "Nair", phone="+91 98000 00222", jobtitle="VP Engineering",
      company="Acme Logistics", city="Kochi", lifecyclestage="opportunity",
      hs_additional_emails="p.nair@example.net;priya.n@example.org")
    # HubSpot refuses a second contact holding her address, even as a secondary email (409 "Contact already exists"), so
    # the duplicate is the realistic kind: same person, work address, same phone. Only the phone links it to her.
    c("c_priya_dup", "pnair.work@example.com", "P.", "Nair", phone="+91 98000 00222", company="Acme Logistics")
    c("c_priya_plus", "priya.nair+events@example.com", "Priya", "N", lifecyclestage="subscriber")
    c("c_dec_co", "priya.nair@example.co", "Priya", "Nair", company="Coastline Foods")
    c("c_dec_nodot", "priyanair@example.com", "Priya", "Nair")
    c("c_dec_2", "priya.nair2@example.com", "Priya", "Nair")
    c("c_dec_au", "priya.nair@example.com.au", "Priya", "Nair", city="Melbourne")
    c("c_dec_swap", "nair.priya@example.com", "Nair", "Priya")
    c("c_dec_samename", "priya.nair@example.org", "Priya", "Nair", city="Delhi", jobtitle="Teacher")
    c("c_dec_xprefix", "xp.someone@example.net", "Xavier", "Pinto", hs_additional_emails="xpriya.nair@example.com")
    c("c_ravi_samephone", "ravi.menon@example.com", "Ravi", "Menon", phone="098000 00222")
    c("c_kavya_offbyone", "kavya.r@example.com", "Kavya", "Rao", phone="+91 98000 00223")
    for i in range(1, 4):
        e(f"n_priya_{i}", "notes", f"<p>{dlg()}</p>", ["c_priya"])
    for i in range(1, 3):
        e(f"t_priya_{i}", "tasks", tkt(), ["c_priya"])
        e(f"cl_priya_{i}", "calls", f"<p>{dlg()}</p>", ["c_priya"], hs_call_to_number="+91 98000 00222")
    e("e_priya_1", "emails", dlg(), ["c_priya"], hs_email_headers=json.dumps({"from": {"email": "priya.nair@example.com"}}))
    e("m_priya_1", "meetings", dlg(), ["c_priya"])
    # unlinked mentions the connector should find (notes/tasks are text-searched)
    e("n_priya_upper", "notes", "<p>PRIYA.NAIR@EXAMPLE.COM asked for the enterprise price list.</p>")
    e("n_priya_mailto", "notes", '<p>Intro via <a href="mailto:priya.nair@example.com">Priya</a>. ' + dlg() + "</p>")
    e("n_priya_reply", "notes", f"<p>Reply from priya.nair@example.com: {dlg()} Acme renews in April.</p>")
    e("t_priya_body", "tasks", "Follow up with priya.nair@example.com about the pilot", hs_task_subject="Pilot follow-up")
    # unlinked mentions in places the connector does not search today
    e("cl_priya_body", "calls", "<p>Left a voicemail, she asked us to write to priya.nair@example.com instead.</p>")
    e("e_priya_body", "emails", "Forwarding the thread from priya.nair@example.com below. " + dlg(), ["c_ravi_samephone"])
    e("m_priya_body", "meetings", "Attendees: priya.nair@example.com, ravi.menon@example.com. " + dlg())
    e("n_priya_phone", "notes", "<p>Call her back on +91 98000 00222 after 6pm.</p>")
    e("n_priya_obfuscated", "notes", "<p>Her address is priya.nair at example dot com.</p>")
    # decoy notes: text that looks like the address but is not it
    e("n_dec_au", "notes", "<p>Melbourne office contact: priya.nair@example.com.au</p>")
    e("n_dec_co", "notes", "<p>Coastline Foods buyer is priya.nair@example.co</p>")
    e("n_dec_nodot", "notes", "<p>Newsletter signup from priyanair@example.com</p>")
    e("n_dec_samename", "notes", "<p>Priya Nair (the Delhi teacher, priya.nair@example.org) asked about school pricing.</p>",
      ["c_dec_samename"])

    # --- Zoë ----------------------------------------------------------------------------------------------------
    c("c_zoe", "zoe.nunez@example.com", "Zoë", "Núñez", city="Sevilla", country="Spain")
    c("c_zoe_ascii", "zoe.nunez@example.org", "Zoe", "Nunez", city="Austin")
    e("n_zoe_1", "notes", f"<p>{dlg()}</p>", ["c_zoe"])
    e("n_zoe_ascii", "notes", f"<p>{dlg()}</p>", ["c_zoe_ascii"])
    e("n_zoe_nameonly", "notes", "<p>Zoë Núñez from Sevilla called about her invoice, no email left.</p>")

    # --- Kiran: volume ------------------------------------------------------------------------------------------
    c("c_kiran", "kiran.heavy@example.com", "Kiran", "Heavy", phone="+91 98000 00333", lifecyclestage="lead")
    for i in range(150):
        e(f"n_kiran_{i}", "notes", f"<p>{dlg()}</p>", ["c_kiran"])
    for i in range(120):
        e(f"t_kiran_{i}", "tasks", tkt(), ["c_kiran"])
    for i in range(60):
        e(f"cl_kiran_{i}", "calls", f"<p>{dlg()}</p>", ["c_kiran"], hs_call_to_number="+91 98000 00333")
    for i in range(130):
        e(f"n_kiran_quote_{i}", "notes", f"<p>Outbound reply #{i} from kiran.heavy@example.com: {dlg()}</p>")

    # --- Arjun: customer to hold ----------------------------------------------------------------------------------
    c("c_arjun", "arjun.customer@example.com", "Arjun", "Mehta", phone="+91 98000 00444", lifecyclestage="customer",
      company="Borealis Foods")
    e("n_arjun_1", "notes", f"<p>Invoice dispute. {dlg()}</p>", ["c_arjun"], ts=TS_RECENT)

    # --- Recycled -------------------------------------------------------------------------------------------------
    c("c_recycled", "old.lead2@example.com", "Old", "Lead")
    e("n_recycled", "notes", "<p>Cold lead, asked to be removed.</p>", ["c_recycled"])

    # --- Filler: realistic noise, some sharing names with each other --------------------------------------------
    domains = ["example.com", "example.net", "example.org"]
    for i in range(fillers):
        first, last = fake.first_name(), fake.last_name()
        if i % 25 == 0:  # same name, different people
            first, last = "Rahul", "Verma"
        email = f"filler{i:04d}.{rnd.choice(['a', 'b', 'c'])}@{rnd.choice(domains)}"
        p = {"phone": f"+91 90000 {i:05d}", "city": fake.city(), "lifecyclestage": rnd.choice(
            ["subscriber", "lead", "marketingqualifiedlead", "salesqualifiedlead", "opportunity", "customer", "other"])}
        if i % 17 == 0:
            p["hs_additional_emails"] = f"alt{i:04d}@example.net"
        c(f"c_fill_{i}", email, first, last, **p)
        for j in range(rnd.choice([1, 1, 2])):
            e(f"n_fill_{i}_{j}", "notes", f"<p>{dlg()}</p>", [f"c_fill_{i}"],
              ts=rnd.choice([TS_OLD, TS_RECENT]))
        if i % 10 == 0:
            e(f"t_fill_{i}", "tasks", tkt(), [f"c_fill_{i}"])
        if i % 30 == 0:  # unlinked note quoting another filler's address: noise for text search
            e(f"n_fill_quote_{i}", "notes", f"<p>Reply from {email}: {dlg()}</p>")
    return contacts, eng


# ------------------------------------------------------------------------------------------------------------------
# HubSpot
class HS:
    def __init__(self):
        tok = os.environ.get("HUBSPOT_ACCESS_TOKEN", "")
        portal = os.environ.get("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "").strip()
        if not tok or not portal:
            sys.exit("Set HUBSPOT_ACCESS_TOKEN and ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID (the test account's id).")
        self.c = httpx.Client(base_url=BASE, timeout=60, headers={"Authorization": "Bearer " + tok})
        info = self.req("GET", "/account-info/v3/details")
        if str(info.get("portalId")) != portal:
            sys.exit("The token belongs to a different HubSpot account than the one you named. Nothing changed.")
        if info.get("accountType") not in ("DEVELOPER_TEST", "SANDBOX"):
            sys.exit(f"Account {portal} is not a developer test account or sandbox. Nothing changed.")
        self.calls = 0

    def req(self, method, path, json_body=None, ok404=False):
        for attempt in range(6):
            time.sleep(0.12)  # private apps: 100-190 requests / 10 s
            r = self.c.request(method, path, json=json_body)
            self.calls = getattr(self, "calls", 0) + 1
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(float(r.headers.get("Retry-After", 2 ** attempt)))
                continue
            if ok404 and r.status_code == 404:
                return None
            if r.status_code >= 400:
                raise RuntimeError(f"HubSpot {r.status_code} on {method} {path}: {r.text[:300]}")
            return r.json() if r.content else {}
        raise RuntimeError(f"HubSpot kept failing on {method} {path}")


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"ids": {}, "archived": []}


def save_state(st: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(st, indent=1, sort_keys=True))


def seed(hs: HS, contacts: dict, eng: list) -> dict:
    st = load_state()
    ids = st["ids"]
    t0 = time.time()
    # contacts: upsert by email, so a rerun finds the same records
    keys = list(contacts)
    for i in range(0, len(keys), 100):
        chunk = keys[i:i + 100]
        todo = [k for k in chunk if k not in ids]
        if not todo:
            continue
        inputs = [{"idProperty": "email", "id": contacts[k]["email"], "properties": contacts[k]} for k in todo]
        try:
            res = hs.req("POST", "/crm/v3/objects/contacts/batch/upsert", {"inputs": inputs})
        except RuntimeError as err:
            print("  batch upsert refused, falling back to one by one:", str(err)[:200])
            res = {"results": []}
            for inp in inputs:
                try:
                    res["results"].append(hs.req("POST", "/crm/v3/objects/contacts/batch/upsert", {"inputs": [inp]})["results"][0])
                except RuntimeError as one:
                    print(f"  could not create {inp['id']}: {str(one)[:200]}")
        by_email = {(r.get("properties") or {}).get("email", "").lower(): str(r["id"]) for r in res.get("results", [])}
        for k in todo:
            if contacts[k]["email"].lower() in by_email:
                ids[k] = by_email[contacts[k]["email"].lower()]
        save_state(st)
    print(f"contacts: {sum(1 for k in contacts if k in ids)}/{len(contacts)}")
    # engagements: batch create per type, linked to their contacts
    for typ in ASSOC:
        rows = [x for x in eng if x[1] == typ and x[0] not in ids]
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            inputs = []
            for key, _, props, links in chunk:
                inp = {"properties": props}
                assoc = [{"to": {"id": ids[ck]}, "types": [{"associationCategory": "HUBSPOT_DEFINED",
                                                             "associationTypeId": ASSOC[typ]}]} for ck in links if ck in ids and ck not in st["archived"]]
                if assoc:
                    inp["associations"] = assoc
                inputs.append(inp)
            res = hs.req("POST", f"/crm/v3/objects/{typ}/batch/create", {"inputs": inputs})
            by_ts = {(r.get("properties") or {}).get("hs_timestamp", "")[:19]: str(r["id"]) for r in res.get("results", [])}
            for key, _, props, _ in chunk:
                rid = by_ts.get(props["hs_timestamp"][:19])
                if rid:
                    ids[key] = rid
            for err in res.get("errors", []):
                print(f"  {typ}: {str(err.get('message'))[:200]}")
            save_state(st)
        print(f"{typ}: {sum(1 for x in eng if x[1] == typ and x[0] in ids)}/{sum(1 for x in eng if x[1] == typ)}")
    for key in ARCHIVE_AFTER_SEED:
        if key in ids and key not in st["archived"]:
            typ = "contacts" if key.startswith("c_") else "notes"
            hs.req("DELETE", f"/crm/v3/objects/{typ}/{ids[key]}", ok404=True)
            st["archived"].append(key)
    save_state(st)
    print(f"done in {time.time() - t0:.0f}s, {hs.calls} API calls; ids in {STATE.relative_to(ROOT.parent)}")
    return st


TYPE_OF = {"n": "notes", "t": "tasks", "cl": "calls", "e": "emails", "m": "meetings", "c": "contacts"}


def _typ(key: str) -> str:
    return TYPE_OF[key.split("_")[0]]


def wipe(hs: HS, engagements_only: bool = False) -> None:
    st = load_state()
    by_type: dict[str, list[str]] = {}
    for key, rid in st["ids"].items():
        if key in st["archived"] or (engagements_only and key.startswith("c_")):
            continue
        by_type.setdefault(_typ(key), []).append(rid)
    for typ, rids in by_type.items():
        # Only archive records that still exist: HubSpot answers 204 to a batch archive that names an already-archived
        # record but then archives nothing in that batch, which left whole generations of seed copies behind.
        live = []
        for i in range(0, len(rids), 100):
            res = hs.req("POST", f"/crm/v3/objects/{typ}/batch/read", {"inputs": [{"id": r} for r in rids[i:i + 100]]})
            live += [str(x["id"]) for x in res.get("results", [])]
        for i in range(0, len(live), 100):
            hs.req("POST", f"/crm/v3/objects/{typ}/batch/archive", {"inputs": [{"id": r} for r in live[i:i + 100]]})
    if engagements_only:
        st["ids"] = {k: v for k, v in st["ids"].items() if k.startswith("c_")}
        st["archived"] = [k for k in st["archived"] if k.startswith("c_")]
        save_state(st)
    else:
        STATE.unlink()
    print("archived the seeded records")


def refresh(hs: HS) -> None:
    """Put the account back to the seeded state after a hunt: archive every seeded activity (some were redacted or
    deleted), forget contacts that were erased, clear holds. The next seed() recreates what is missing."""
    wipe(hs, engagements_only=True)
    st = load_state()
    keys = [k for k in st["ids"] if k not in st["archived"]]
    alive: dict[str, dict] = {}
    for i in range(0, len(keys), 100):
        chunk = keys[i:i + 100]
        res = hs.req("POST", "/crm/v3/objects/contacts/batch/read", {
            "inputs": [{"id": st["ids"][k]} for k in chunk], "properties": ["erasure_desk_hold"]})
        alive.update({str(r["id"]): r.get("properties") or {} for r in res.get("results", [])})
    gone = [k for k in keys if st["ids"][k] not in alive]
    for k in gone:
        del st["ids"][k]
    held = [st["ids"][k] for k in keys if k not in gone and alive[st["ids"][k]].get("erasure_desk_hold")]
    if held:
        hs.req("POST", "/crm/v3/objects/contacts/batch/update", {"inputs": [
            {"id": r, "properties": {"erasure_desk_hold": "", "erasure_desk_hold_until": ""}} for r in held]})
    save_state(st)
    print(f"refresh: {len(gone)} erased contacts will be recreated, {len(held)} holds cleared")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wipe", action="store_true")
    ap.add_argument("--wipe-engagements", action="store_true", help="archive seeded notes/tasks/calls/emails/meetings only")
    ap.add_argument("--refresh", action="store_true", help="after a hunt: reset to the seeded state, then seed")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fillers", type=int, default=300)
    a = ap.parse_args()
    if a.wipe or a.wipe_engagements:
        wipe(HS(), engagements_only=a.wipe_engagements)
        return
    dialogues, tickets = load_texts()
    contacts, eng = build(dialogues, tickets, a.fillers)
    by = {}
    for _, t, _, _ in eng:
        by[t] = by.get(t, 0) + 1
    print(f"built {len(contacts)} contacts, " + ", ".join(f"{n} {t}" for t, n in sorted(by.items())))
    if a.dry_run:
        return
    hs = HS()
    if a.refresh:
        refresh(hs)
    seed(hs, contacts, eng)


if __name__ == "__main__":
    main()
