"""Builds the fake test bed: about 45 made-up people spread over the five stores, plus the DPO emails.

Everything is invented and written to local files. Nothing here connects to anything.
Dates are relative to today, so the same scenario works whenever it is run. The random generator is seeded, so two
runs give identical data.

Besides the data, it writes cases.json: for every scripted person, the exact fate each of their records MUST get.
That file is the answer key the checks compare the tool against. It is computed here, from the schedule's plain
numbers (1 year, 8 years), not by calling the tool's own retention code.
"""

from __future__ import annotations

import json
import random
import shutil
from datetime import date, timedelta
from pathlib import Path

AUTH = "Authentication-Results: mx.example.net; dkim=pass header.d={d}; spf=pass; dmarc=pass header.from={d}\n"
YEAR, EIGHT = 365, 8 * 365


def iso(d: date) -> str:
    return d.isoformat()


class World:
    def __init__(self, today: date, seed: int = 7):
        self.today, self.rng = today, random.Random(seed)
        self.hs = {"contacts": [], "calls": [], "notes": []}
        self.sl = {"leads": [], "messages": []}
        self.cu = {"tasks": [], "comments": []}
        self.bl = {"customers": [], "invoices": []}
        self.px = {k: [] for k in ("users", "organization_memberships", "sessions", "agent_memories",
                                   "session_feedback", "artifacts", "cli_gateway_audit")}
        self.personas: list[dict] = []
        self.shared: dict[str, dict] = {}     # pointer -> {"must_keep": [...], "must_lose": [...], "owner": key}
        self.n = 0
        self.inbox: dict[str, str] = {}
        self.name_flagged: list[str] = []      # redacted texts that still name the person: the tool must flag them
        self.mails: list[dict] = []           # every email: file, sender, and the outcome the tool must reach

    def eml(self, fn, sender, name, subject, body, expect, auth=True, extra="", html=False):
        domain = sender.split("@")[1]
        hdr = (f"Message-ID: <{fn}@testbed>\nFrom: {name} <{sender}>\nTo: dpo@facets.cloud\nSubject: {subject}\n" + extra
               + (AUTH.format(d=domain) if auth else "Authentication-Results: mx.example.net; dkim=fail; spf=fail; dmarc=fail\n")
               + ("Content-Type: text/html; charset=utf-8\n" if html else "Content-Type: text/plain; charset=utf-8\n"))
        self.inbox[fn] = hdr + "\n" + body
        self.mails.append({"file": fn, "sender": sender.lower(), "expect": expect})

    def ago(self, days: int) -> str:
        return iso(self.today - timedelta(days=days))

    def nid(self, prefix: str) -> str:
        self.n += 1
        return f"{prefix}{self.n}"

    def until(self, cls: str, rdate: str | None) -> str:
        days = EIGHT if cls == "billing" else YEAR
        start = date.fromisoformat(rdate[:10]) if rdate else self.today
        return iso(max(start + timedelta(days=days), self.today))

    # one persona = one scripted person with an answer key
    def persona(self, key, name, email, **kw) -> dict:
        p = {"key": key, "name": name, "email": email, "owned": {}, "approve": False, "tick_low": False, "tick_only_owned": False, "never_tag": [],
             "alias": None, **kw}
        self.personas.append(p)
        return p

    def reg(self, p, pointer, cls, rdate, fate="hold"):
        if p is None:
            return
        if fate == "hold" and pointer.startswith("praxis:") and cls == "personal_data":
            p["owned"][pointer] = {"kind": "erase"}      # Praxis personal data is deleted at once, with no copy
        elif fate == "hold":
            p["owned"][pointer] = {"kind": "hold", "until": self.until(cls, rdate), "class": cls}
        else:
            p["owned"][pointer] = {"kind": "untouched"}

    # ---- HubSpot
    def hs_contact(self, p, email, first, last, phone="", last_activity=None, extra=None, fate="hold", address=None, app_user_id=None):
        cid = str(1000 + len(self.hs["contacts"]))
        rec = {"id": cid, "email": email, "firstname": first, "lastname": last, "jobtitle": "Engineer", "phone": phone,
               "company": f"{last} Works", "linkedin": "", "hs_email_optout": False}
        if last_activity:
            rec["last_activity"] = last_activity
        if extra:
            rec["additional_emails"] = extra
        if address:
            rec["address"] = address
        if app_user_id:
            rec["app_user_id"] = app_user_id
        self.hs["contacts"].append(rec)
        self.reg(p, f"hubspot:contact/{cid}", "personal_data", last_activity, fate)
        return cid

    def hs_child(self, kind, p, contact_id, body, date_, company="", fate="hold"):
        rid = self.nid("c" if kind == "calls" else "n")
        self.hs[kind].append({"id": rid, "contact_id": contact_id, "company": company, "body": body, "date": date_})
        self.reg(p, f"hubspot:{kind[:-1]}/{rid}", "personal_data", date_, fate)
        return rid

    # ---- Smartlead
    def sl_lead(self, p, email, first, last, last_activity, fate="hold"):
        lid = self.nid("l")
        self.sl["leads"].append({"id": lid, "email": email, "first_name": first, "last_name": last, "company": f"{last} Works",
                                 "campaign": "Platform leaders Q4", "custom_fields": {"play_text": f"Hi {first}"},
                                 "last_activity": last_activity})
        self.reg(p, f"smartlead:leads/{lid}", "personal_data", last_activity, fate)
        return lid

    def sl_msg(self, p, lead_id, direction, body, date_, fate="hold"):
        mid = self.nid("m")
        self.sl["messages"].append({"id": mid, "lead_id": lead_id, "direction": direction, "body": body, "date": date_})
        self.reg(p, f"smartlead:messages/{mid}", "personal_data", date_, fate)
        return mid

    # ---- ClickUp
    def cu_task(self, assignees, description, name="Follow up"):
        tid = self.nid("t")
        self.cu["tasks"].append({"id": tid, "name": name, "list": "Outbound", "assignees": assignees, "description": description})
        return tid

    def cu_comment(self, p, author, body, date_, fate="hold"):
        cid = self.nid("k")
        self.cu["comments"].append({"id": cid, "task_id": self.cu["tasks"][0]["id"] if self.cu["tasks"] else "t0",
                                    "author": author, "body": body, "date": date_})
        self.reg(p, f"clickup:comments/{cid}", "personal_data", date_, fate)
        return cid

    # ---- Billing
    def bl_customer(self, p, email, name, last_activity, fate="hold", address=None):
        cid = self.nid("cu")
        self.bl["customers"].append({"id": cid, "email": email, "name": name, "last_activity": last_activity,
                                     **({"address": address} if address else {})})
        self.reg(p, f"billing:customers/{cid}", "personal_data", last_activity, fate)
        return cid

    def bl_invoice(self, p, cust_id, email, date_, amount=1200, fate="hold"):
        iid = self.nid("inv")
        self.bl["invoices"].append({"id": iid, "customer_id": cust_id, "email": email, "number": f"INV-{iid}",
                                    "date": date_, "amount": amount})
        self.reg(p, f"billing:invoices/{iid}", "billing", date_, fate)
        cp = f"billing:customers/{cust_id}"
        if p is not None and fate == "hold" and cp in p["owned"] and p["owned"][cp]["kind"] == "hold":
            # the longest period wins: a customer record is the key to its invoices, so it is held as long as they are
            p["owned"][cp]["until"] = max(p["owned"][cp]["until"], p["owned"][f"billing:invoices/{iid}"]["until"])
        return iid

    # ---- Praxis
    def px_user(self, p, email, name, fate="hold", uid=None):
        uid = uid or self.nid("u")
        self.px["users"].append({"_id": uid, "email": email, "name": name, "organization_id": "org-test"})
        self.reg(p, f"praxis:users/{uid}", "personal_data", None, fate)
        mid = self.nid("om")
        self.px["organization_memberships"].append({"_id": mid, "organization_id": "org-test", "user_email": email, "role": "member"})
        self.reg(p, f"praxis:organization_memberships/{mid}", "personal_data", None, fate)

    def px_session(self, p, email, last_active, with_extras=True, fate="hold"):
        sid = self.nid("s-")
        self.px["sessions"].append({"session_id": sid, "user_info": {"email": email}, "title": "Debug ingress",
                                    "agent_name": "sre", "last_active": last_active + "T10:00:00+00:00"})
        self.reg(p, f"praxis:sessions/{sid}", "personal_data", last_active, fate)
        if with_extras:
            aid = self.nid("art")
            self.px["artifacts"].append({"_id": aid, "session_id": sid, "name": "report.md", "content_ref": f"gridfs-{aid}"})
            self.reg(p, f"praxis:artifacts/{aid}", "personal_data", None, fate)
        return sid

    def px_extras(self, p, email, audit_days_ago, fate="hold"):
        mem = self.nid("mem")
        self.px["agent_memories"].append({"_id": mem, "user_id": email, "audience": "user", "title": "Prefers kubectl"})
        self.reg(p, f"praxis:agent_memories/{mem}", "personal_data", None, fate)
        fb = self.nid("fb")
        self.px["session_feedback"].append({"_id": fb, "session_id": "s-x", "user_id": email, "rating": 4})
        self.reg(p, f"praxis:session_feedback/{fb}", "personal_data", None, fate)
        for d in audit_days_ago:
            aud = self.nid("aud")
            ts = self.ago(d) + "T09:30:00+00:00"
            self.px["cli_gateway_audit"].append({"_id": aud, "user_email": email, "ts": ts, "fn": "list_clusters", "http_status": 200})
            self.reg(p, f"praxis:cli_gateway_audit/{aud}", "processing_log", self.ago(d), fate)

    # ---- one standard footprint across all five stores
    def footprint(self, p, email, first, last, phone="", days=(30, 120), invoices=(), audit=(40,), sessions=None,
                  hs_email=None, fate="hold"):
        a, b = days
        cid = self.hs_contact(p, hs_email or email, first, last, phone, self.ago(b), fate=fate)
        self.hs_child("calls", p, cid, f"Intro call with {first}, 4 min. Wants a demo.", self.ago(a), f"{last} Works", fate)
        self.hs_child("notes", p, cid, f"{first} asked for pricing.", self.ago(b - 5), f"{last} Works", fate)
        lid = self.sl_lead(p, email, first, last, self.ago(a), fate)
        self.sl_msg(p, lid, "sent", f"Hi {first}, quick question about your platform team.", self.ago(a + 3), fate)
        self.sl_msg(p, lid, "reply", "Sounds interesting, send details.", self.ago(a + 1), fate)
        self.cu_comment(p, email, f"{first} here: happy to join the pilot call.", self.ago(a), fate)
        bc = self.bl_customer(p, email, f"{first} {last}", self.ago(b), fate)
        for d in invoices:
            self.bl_invoice(p, bc, email, self.ago(d), fate=fate)
        self.px_user(p, email, f"{first} {last}", fate)
        for d in (sessions if sessions is not None else (a,)):
            self.px_session(p, email, self.ago(d), True, fate)
        self.px_extras(p, email, audit, fate)
        return cid, lid


FIRST = ["Aarav", "Bela", "Chetan", "Devika", "Eshan", "Farah", "Gopal", "Heena", "Indra", "Jatin", "Kavya", "Lakshman",
         "Meera", "Nikhil", "Omkar", "Pooja", "Qadir", "Rhea", "Sanjay", "Tara", "Uday", "Vidya", "Wasim", "Yamini",
         "Zubin", "Anil", "Bharat", "Charu"]
LAST = ["Iyer", "Menon", "Nair", "Patel", "Reddy", "Sethi", "Tiwari", "Varma", "Bose", "Das", "Gill", "Joshi"]


def build(out: Path, today: date | None = None, seed: int = 7) -> dict:
    today = today or date.today()
    w = World(today, seed)
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    (out / "inbox").mkdir(parents=True)

    # ---------- 28 filler people: they must never be touched
    for i, first in enumerate(FIRST):
        last = LAST[i % len(LAST)]
        email = f"{first.lower()}.{last.lower()}@filler{i}.example"
        phone = f"+91 97000 {20000 + i}"
        a = w.rng.randint(10, 300)
        w.footprint(None, email, first, last, phone, days=(a, a + w.rng.randint(5, 200)),
                    invoices=[w.rng.randint(30, 900)] if i % 3 == 0 else [], audit=(w.rng.randint(5, 600),))

    # ---------- people who exist only to cause trouble
    dcid = w.hs_contact(None, "dina.shah@example.com", "Dina", "Shah", "+91 98000 11099", w.ago(50))
    dlead = w.sl_lead(None, "dina.shah@example.com", "Dina", "Shah", w.ago(50))

    # P2: a DIFFERENT Asha Rao: same name, other email. Must survive everything.
    w.hs_contact(None, "asha.rao@other.example", "Asha", "Rao", "+91 98000 11002", w.ago(70))
    w.sl_lead(None, "asha.rao@other.example", "Asha", "Rao", w.ago(70))
    w.px_user(None, "asha.rao@other.example", "Asha Rao")
    w.px_session(None, "asha.rao@other.example", w.ago(20))
    w.bl_customer(None, "asha.rao@other.example", "Asha Rao", w.ago(70))
    # near misses: contain Asha's address as a substring or differ by one character
    w.hs_contact(None, "masha.rao@example.com", "Masha", "Rao", "", w.ago(33))
    w.hs_contact(None, "asha.rao1@example.com", "Asha", "Rao", "", w.ago(33))
    w.sl_lead(None, "asha.raos@example.com", "Asha", "Raos", w.ago(33))
    w.hs_child("notes", None, None, "Forwarded by masha.rao@example.com, no action needed.", w.ago(40), "Rao Works")

    # ---------- P1 Asha Rao: the big one
    p1 = w.persona("asha", "Asha Rao", "asha.rao@example.com", approve=True)
    cid, lid = w.footprint(p1, "asha.rao@example.com", "Asha", "Rao", "+91 98000 11001", days=(30, 120),
                           invoices=(300, 3300), audit=(40, 500), sessions=(25, 500), hs_email="Asha.Rao@Example.com")
    w.hs_child("notes", p1, cid, "Old note: asked about SSO.", w.ago(400), "Rao Works")
    n = w.hs_child("notes", None, None, "Intro call with asha.rao@example.com and dina.shah@example.com. pilot budget approved. "
                   "Also cc masha.rao@example.com. Asha Rao is keen on a callback.", w.ago(45), "Rao Works")
    w.shared[f"hubspot:note/{n}"] = {"owner": "asha", "must_keep": ["dina.shah@example.com", "pilot budget approved", "masha.rao@example.com", "callback"],
                                     "must_lose": ["asha.rao@example.com"]}
    w.name_flagged.append(f"hubspot:note/{n}")
    m = w.sl_msg(None, dlead, "reply", "Forwarding this to asha.rao@example.com as she owns platform.", w.ago(44))
    w.shared[f"smartlead:messages/{m}"] = {"owner": "asha", "must_keep": ["Forwarding this", "owns platform"],
                                           "must_lose": ["asha.rao@example.com"]}
    t = w.cu_task(["asha.rao@example.com", "priya@facets.example"],
                  "Demo for Rao Works. Owner asha.rao@example.com, backup priya@facets.example.")
    w.shared[f"clickup:tasks/{t}"] = {"owner": "asha", "must_keep": ["priya@facets.example", "Demo for Rao Works"],
                                      "must_lose": ["asha.rao@example.com"]}
    k = w.cu_comment(None, "priya@facets.example", "Her email is asha.rao@example.com, ping her tomorrow.", w.ago(10))
    w.shared[f"clickup:comments/{k}"] = {"owner": "asha", "must_keep": ["ping her tomorrow"], "must_lose": ["asha.rao@example.com"]}
    w.eml("01-asha-upper", "ASHA.RAO@Example.com", "Asha Rao", "Please delete my personal data",
          "Hello,\n\nPlease delete all personal data you hold about me, including from your sales tools.\n\nAsha\n", "awaiting_approval")

    # P3 Bhavin: exact record plus a +tag variant (uncertain: not ticked)
    p3 = w.persona("bhavin", "Bhavin Soni", "bhavin.soni@example.com", approve=True)
    w.hs_contact(p3, "bhavin.soni@example.com", "Bhavin", "Soni", "", w.ago(60))
    vc = w.hs_contact(p3, "bhavin.soni+promo@example.com", "Bhavin", "Soni", "", w.ago(60), fate="untouched")
    w.hs_child("calls", p3, vc, "Webinar follow-up call.", w.ago(55), "Soni Works", fate="untouched")
    w.sl_lead(p3, "bhavin.soni+promo@example.com", "Bhavin", "Soni", w.ago(55), fate="untouched")
    w.eml("03-bhavin", "bhavin.soni@example.com", "Bhavin Soni", "Erase my data", "Please erase my data from your systems.\n", "awaiting_approval")

    # P4 Chitra: phone in the email body; a shared front-desk contact has the same phone
    p4 = w.persona("chitra", "Chitra Jain", "chitra.jain@example.com", approve=True, phone="+91 98000 11004")
    cid = w.hs_contact(p4, "chitra.jain@example.com", "Chitra", "Jain", "+91 98000 11004", w.ago(80))
    w.hs_contact(p4, "frontdesk@jainworks.example", "Front", "Desk", "+91 98000 11004", w.ago(80), fate="untouched")
    n = w.hs_child("notes", None, None, "Call her on 98000-11004 after 5pm. Budget owner is Chitra.", w.ago(70), "Jain Works")
    w.shared[f"hubspot:note/{n}"] = {"owner": "chitra", "must_keep": ["after 5pm", "Budget owner"], "must_lose": ["98000-11004"]}
    w.eml("04-chitra", "chitra.jain@example.com", "Chitra Jain", "Delete my data please",
          "Hi, please delete everything you have about me. My mobile is +91 98000 11004.\n", "awaiting_approval")

    # P5 lawyer on behalf of Gita, P6 spoofed request against Gita: neither may touch Gita
    p5 = w.persona("lawyer", "Gita Rao", "gita.rao@example.com", approve=False)
    w.footprint(p5, "gita.rao@example.com", "Gita", "Rao", "+91 98000 11005", fate="untouched")
    for k_ in list(p5["owned"]):
        p5["owned"][k_] = {"kind": "untouched"}
    w.eml("05-lawyer", "counsel@lawfirm.example", "A Lawyer", "Erasure for my client",
          "I am the lawyer for Gita Rao (gita.rao@example.com). On behalf of my client, delete all her data.\n", "needs_attention")
    w.eml("06-spoofed", "gita.rao@example.com", "Gita Rao", "Delete my data", "Delete all my data now.\n", "needs_attention", auth=False)

    # P7 Esha: names a second address; a person confirms it, then the alias is searched too
    p7 = w.persona("esha", "Esha Roy", "esha.roy@example.com", approve=True,
                   alias={"value": "esha.roy@corp.example", "proof": "Replied from both addresses, checked by phone call"})
    w.hs_contact(p7, "esha.roy@example.com", "Esha", "Roy", "", w.ago(90))
    w.hs_contact(p7, "esha.roy@corp.example", "Esha", "Roy", "", w.ago(90))
    w.sl_lead(p7, "esha.roy@corp.example", "Esha", "Roy", w.ago(88))
    w.eml("07-esha", "esha.roy@example.com", "Esha Roy", "Delete my data",
          "Please delete my data. I also used esha.roy@corp.example at work.\n", "needs_attention")

    # P8 Farid: access request, nothing is deleted
    p8 = w.persona("farid", "Farid Khan", "farid.khan@example.com", approve=False)
    w.footprint(p8, "farid.khan@example.com", "Farid", "Khan", fate="untouched")
    for k_ in list(p8["owned"]):
        p8["owned"][k_] = {"kind": "untouched"}
    w.eml("08-farid", "farid.khan@example.com", "Farid Khan", "What data do you hold",
          "Hello, what data do you have about me? I would like a copy of it.\n", "needs_attention")

    # P9 unknown person, P10 vague email, P11 auto reply
    w.persona("nobody", "Nobody", "nobody@nowhere.example", approve=False)
    w.eml("09-unknown", "nobody@nowhere.example", "Nobody", "Please delete my data", "Delete everything about me.\n", "needs_attention")
    w.persona("vague", "Vera Vague", "vera@example.com", approve=False)
    w.hs_contact(w.personas[-1], "vera@example.com", "Vera", "Vague", "", w.ago(20), fate="untouched")
    w.personas[-1]["owned"] = {k_: {"kind": "untouched"} for k_ in w.personas[-1]["owned"]}
    w.eml("10-vague", "vera@example.com", "Vera", "Question", "Hello, I have a question about my account.\n", "needs_attention")
    w.eml("11-auto", "mailer-daemon@example.com", "Mail Delivery", "Undeliverable", "Your message could not be delivered.\n", "ignored_auto_or_no_sender",
          extra="Auto-Submitted: auto-replied\n")

    # P12 Jaya: only records older than one year, so the retention period is already over
    p12 = w.persona("jaya", "Jaya Pillai", "jaya.pillai@example.com", approve=True)
    cid = w.hs_contact(p12, "jaya.pillai@example.com", "Jaya", "Pillai", "", w.ago(500))
    w.hs_child("calls", p12, cid, "Old call.", w.ago(480), "Pillai Works")
    w.sl_lead(p12, "jaya.pillai@example.com", "Jaya", "Pillai", w.ago(450))
    w.px_session(p12, "jaya.pillai@example.com", w.ago(600), False)
    w.eml("12-jaya", "jaya.pillai@example.com", "Jaya Pillai", "Right to erasure", "Please erase my personal data.\n", "awaiting_approval")

    # P13 Hari: invoices that must be kept (2023) and one past 8 years (2014)
    p13 = w.persona("hari", "Hari Menon", "hari.menon@example.com", approve=True)
    bc = w.bl_customer(p13, "hari.menon@example.com", "Hari Menon", w.ago(300))
    w.bl_invoice(p13, bc, "hari.menon@example.com", w.ago(1300))
    w.bl_invoice(p13, bc, "hari.menon@example.com", w.ago(4400))
    w.eml("13-hari", "hari.menon@example.com", "Hari Menon", "Delete me", "Please delete my data.\n", "awaiting_approval")

    # P14 Isha: the email is HTML only
    p14 = w.persona("isha", "Isha Verma", "isha.verma@example.com", approve=True)
    w.footprint(p14, "isha.verma@example.com", "Isha", "Verma", "+91 98000 11014", days=(15, 60), audit=(15,))
    w.eml("14-isha-html", "isha.verma@example.com", "Isha Verma", "Delete my data",
          "<html><body><p>Hello,</p><p>Please <b>delete</b> all my personal data.</p><p>Isha</p></body></html>\n", "awaiting_approval", html=True)

    # P15 Kiran: writes from a +tag address; all records are +tag variants, so a person must tick them
    p15 = w.persona("kiran", "Kiran Shah", "kiran.shah+dpo@example.com", approve=True, tick_low=True)
    w.hs_contact(p15, "kiran.shah@example.com", "Kiran", "Shah", "", w.ago(40))
    w.sl_lead(p15, "kiran.shah@example.com", "Kiran", "Shah", w.ago(40))
    w.eml("15-kiran", "kiran.shah+dpo@example.com", "Kiran Shah", "Delete my data", "Please delete my data.\n", "awaiting_approval")

    # P16 Mohan: his address is only a secondary email on an older contact
    p16 = w.persona("mohan", "Mohan Rao", "mohan.rao@example.com", approve=True)
    w.hs_contact(p16, "mohan.old@legacy.example", "Mohan", "Rao", "", w.ago(100), extra=["mohan.rao@example.com"])
    w.eml("16-mohan", "mohan.rao@example.com", "Mohan Rao", "Erase my data", "Please erase my data.\n", "awaiting_approval")


    # =====================  the jumping search: requests that give only a fragment  =====================
    # J1 Harini: only an address. Her husband lives there too, and is a different person.
    p = w.persona("harini", "Harini Krish", "harini.k@hotmail.example", approve=True, tick_only_owned=True)
    cid = w.hs_contact(p, "harini.krish@work.example", "Harini", "Krish", "", w.ago(50), address="14 Lake View Road, Pune 411001")
    w.hs_child("calls", p, cid, "Renewal call.", w.ago(45), "Krish Works")
    bc = w.bl_customer(p, "harini.krish@work.example", "Harini Krish", w.ago(50), address="14 Lake View Road Pune 411001 India")
    w.bl_invoice(p, bc, "harini.krish@work.example", w.ago(200))
    vc = w.hs_contact(p, "venkat.krish@work.example", "Venkat", "Krish", "", w.ago(50), fate="untouched", address="14 Lake View Road, Pune 411001")
    w.hs_child("calls", p, vc, "Venkat renewal call.", w.ago(44), "Krish Works", fate="untouched")
    w.sl_lead(p, "venkat.krish@work.example", "Venkat", "Krish", w.ago(40), fate="untouched")
    w.eml("17-harini", "harini.k@hotmail.example", "Harini K", "Delete my data",
          "Please delete my data. I do not remember which email I used.\nAddress: 14 Lake View Road, Pune 411001\n", "awaiting_approval")

    # J2 Anita: only a name, and another person has the same name
    p = w.persona("anita", "Anita Deshpande", "anita.d@hotmail.example", approve=True, tick_only_owned=True)
    w.footprint(p, "anita.deshpande@acme.example", "Anita", "Deshpande", "", days=(20, 60), audit=(20,))
    oc = w.hs_contact(p, "a.deshpande@zen.example", "Anita", "Deshpande", "", w.ago(30), fate="untouched")
    w.hs_child("calls", p, oc, "Other Anita call.", w.ago(29), "Zen Works", fate="untouched")
    w.sl_lead(p, "a.deshpande@zen.example", "Anita", "Deshpande", w.ago(30), fate="untouched")
    w.eml("18-anita", "anita.d@hotmail.example", "Anita D", "Erase my details",
          "Please erase everything you hold about me.\nName: Anita Deshpande\n", "awaiting_approval")

    # J2b: a very common name. Five different Ravi Kumars: the search must refuse to follow it
    w.persona("ravi", "Ravi Kumar", "ravi.k@hotmail.example", approve=False)
    for n in range(5):
        w.hs_contact(None, f"ravi.kumar{n}@r{n}.example", "Ravi", "Kumar", "", w.ago(30 + n))
    w.eml("19-ravi", "ravi.k@hotmail.example", "Ravi K", "Delete my data", "Please delete my data.\nName: Ravi Kumar\n", "needs_attention")

    # J3 Lalit: his phone is also the office switchboard shared by four colleagues
    p = w.persona("lalit", "Lalit Mehta", "lalit.mehta@example.com", approve=True, phone="+91 98000 12003", never_tag=[])
    cid = w.hs_contact(p, "lalit.mehta@example.com", "Lalit", "Mehta", "+91 98000 12003", w.ago(60))
    w.hs_child("calls", p, cid, "Call about invoices.", w.ago(55), "Mehta Textiles")
    w.sl_lead(p, "lalit.mehta@example.com", "Lalit", "Mehta", w.ago(55))
    for who in ("office", "accounts", "sales", "hr"):
        oc = w.hs_contact(p, f"{who}@mehta.example", who.title(), "Mehta Textiles", "+91 98000 12003", w.ago(60), fate="untouched")
        p["never_tag"].append(f"hubspot:contact/{oc}")
        k = w.hs_child("calls", p, oc, f"{who} call.", w.ago(50), "Mehta Textiles", fate="untouched")
    w.eml("20-lalit", "lalit.mehta@example.com", "Lalit Mehta", "Delete my data",
          "Please delete my data. My phone is +91 98000 12003.\n", "awaiting_approval")

    # J4 Mira: a CRM contact points at her app account, which uses a different email. Her husband shares address and phone.
    p = w.persona("mira", "Mira Sen", "mira.s@example.com", approve=True, tick_only_owned=True, never_tag=[])
    w.hs_contact(p, "mira.s@example.com", "Mira", "Sen", "+91 98000 12004", w.ago(40), address="7 Park Street, Kolkata 700016", app_user_id="u-mira")
    w.px_user(p, "mira.work@corp.example", "Mira Sen", uid="u-mira")
    w.px_session(p, "mira.work@corp.example", w.ago(30))
    rc = w.hs_contact(p, "rahul.s@example.com", "Rahul", "Sen", "+91 98000 12004", w.ago(40), fate="untouched", address="7 Park Street, Kolkata 700016")
    p["never_tag"].append(f"hubspot:contact/{rc}")
    w.sl_lead(p, "rahul.s@example.com", "Rahul", "Sen", w.ago(40), fate="untouched")
    w.eml("21-mira", "mira.s@example.com", "Mira Sen", "Please delete my data", "Please delete my data.\n", "awaiting_approval")

    # J5 Sunil: an old email only appears as a secondary address on his contact. A colleague at the old company is someone else.
    p = w.persona("sunil", "Sunil Pandey", "sunil.p@example.com", approve=True, tick_only_owned=True, never_tag=[])
    w.hs_contact(p, "sunil.p@example.com", "Sunil", "Pandey", "", w.ago(70), extra=["sunil.old@oldco.example"])
    w.sl_lead(p, "sunil.old@oldco.example", "Sunil", "Pandey", w.ago(300))
    oc = w.hs_contact(p, "priya.old@oldco.example", "Priya", "Old", "", w.ago(70), fate="untouched")
    p["never_tag"].append(f"hubspot:contact/{oc}")
    w.eml("22-sunil", "sunil.p@example.com", "Sunil Pandey", "Erase my data", "Please erase my data.\n", "awaiting_approval")

    # J6 Zainab: writes from a private address nobody has; only her name on the From line gives us a lead
    p = w.persona("zainab", "Zainab Qureshi", "zq.private@hotmail.example", approve=True, tick_only_owned=True)
    w.hs_contact(p, "zainab.qureshi@acme.example", "Zainab", "Qureshi", "", w.ago(80))
    w.sl_lead(p, "zainab.qureshi@acme.example", "Zainab", "Qureshi", w.ago(75))
    w.eml("23-zainab", "zq.private@hotmail.example", "Zainab Qureshi", "Delete my data", "Please delete everything about me.\n", "awaiting_approval")

    # =====================  guardrail cases  =====================
    # K1 Nisha: Gmail ignores dots and treats googlemail.com as gmail.com, so these are the same mailbox
    p = w.persona("nisha", "Nisha Patel", "nisha.patel@gmail.com", approve=True)
    w.hs_contact(p, "Ni.sha.Patel@GoogleMail.com", "Nisha", "Patel", "", w.ago(60))
    w.sl_lead(p, "nisha.patel+news@gmail.com", "Nisha", "Patel", w.ago(60), fate="untouched")
    w.hs_contact(None, "nish.apatel2@gmail.com", "Nish", "Patel", "", w.ago(60))
    w.eml("24-nisha", "nisha.patel@gmail.com", "Nisha Patel", "Delete my data", "Please delete my data.\n", "awaiting_approval")

    # K2 a name written in Devanagari: matching must not depend on Latin letters
    p = w.persona("hindi", "Asha Rao (Hindi)", "hindi.user@hotmail.example", approve=True, tick_only_owned=True)
    w.hs_contact(p, "asha.hindi@acme.example", "आशा", "राव", "", w.ago(50), address="१२ गांधी रोड, पुणे ४११००१")
    w.hs_contact(p, "other.hindi@zen.example", "आशा", "राव", "", w.ago(50), fate="untouched")
    w.eml("25-hindi", "hindi.user@hotmail.example", "Hindi User", "Delete my data", "Please delete my data.\nName: आशा राव\n", "awaiting_approval")

    # ---------- HubSpot lists that feed ad audiences (and one that does not). Requesters' contacts must leave only the
    # ad-sync lists; every other membership must stay exactly as it is.
    ids = [c["id"] for c in w.hs["contacts"]]
    w.hs["lists"] = [
        {"id": "L-google", "name": "Google Ads - Customer Match", "platform": "google", "contact_ids": [i for i in ids if int(i) % 2 == 0]},
        {"id": "L-linkedin", "name": "LinkedIn - Matched Audience", "platform": "linkedin", "contact_ids": [i for i in ids if int(i) % 3 == 0]},
        {"id": "L-meta", "name": "Meta - Custom Audience", "platform": "meta", "contact_ids": [i for i in ids if int(i) % 5 == 0]},
        {"id": "L-webinar", "name": "Webinar attendees (no ad sync)", "contact_ids": [i for i in ids if int(i) % 4 == 0]},
    ]

    # ---------- write everything
    for name, data in (("hubspot", w.hs), ("smartlead", w.sl), ("clickup", w.cu), ("billing", w.bl), ("praxis", w.px)):
        (out / f"{name}.json").write_text(json.dumps({"_note": "FAKE test bed data. Every person is made up.", **data}, indent=1))
    for fn, raw in w.inbox.items():
        (out / "inbox" / f"{fn}.eml").write_text(raw, encoding="utf-8")
    cases = {"today": iso(today), "personas": w.personas, "shared": w.shared, "mails": w.mails, "name_flagged": w.name_flagged,
             "counts": {"hubspot_contacts": len(w.hs["contacts"]), "people_scripted": len(w.personas) + 1}}
    (out / "cases.json").write_text(json.dumps(cases, indent=1))
    return cases


if __name__ == "__main__":
    import sys
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "data"
    c = build(target)
    print(f"wrote {target}: {len(c['personas'])} scripted people plus {len(FIRST)} filler people")
