"""The invented people in the dummy HubSpot. Every name, address and number is made up (example.* domains are reserved).

Each person is there to test one thing the real connector must get right. CASES is the answer key the end-to-end
check (testbed/hubspot_e2e.py) and the tests read.
"""

from __future__ import annotations

import random

OLD = "2025-06-10T09:00:00.000Z"      # more than a year ago: a held record is already due for deletion
RECENT = "2026-11-20T09:00:00.000Z"   # inside the 1-year minimum: held until late 2027

CASES = {
    "asha": {"email": "asha.rao@example.com", "phone": "+91 98000 00101",
             "why": "the full picture: contact, company, deal, calls, email, meeting, task, note, a company note and an "
                    "owner task that quote her address, and a second address"},
    "bhavin": {"email": "bhavin.soni@example.org", "why": "shares Asha's phone number: must only ever be a low-confidence match"},
    "dina": {"email": "dina.shah@example.com", "why": "a note mentions Asha by first name only: must not be touched"},
    "meera": {"email": "meera.iyer@example.com", "why": "stored as Meera.Iyer@Example.COM: the match must ignore case"},
    "kiran": {"email": "kiran.busy@example.com",
              "why": "520 calls and 130 company notes: association paging past 500, search paging past 100, rate limits"},
    "farid": {"email": "farid.khan@example.net", "why": "this address is only his secondary email (hs_additional_emails)"},
    "old": {"email": "old.lead@example.com", "why": "already deleted to HubSpot's recycling bin: search cannot see it"},
}


def build(hs) -> None:
    rnd = random.Random(42)
    acme = hs.add("companies", {"name": "Acme Logistics", "domain": "acme.example.com", "city": "Pune", "country": "India"}, "7001", OLD)
    boreal = hs.add("companies", {"name": "Borealis Foods", "domain": "borealis.example.com", "country": "India"}, "7002", OLD)
    kestrel = hs.add("companies", {"name": "Kestrel Labs", "domain": "kestrel.example.com", "country": "India"}, "7003", OLD)

    # --- Asha: the main case ---------------------------------------------------------------------------------------
    asha = hs.add("contacts", {"email": "asha.rao@example.com", "firstname": "Asha", "lastname": "Rao",
                               "phone": "+91 98000 00101", "jobtitle": "Head of Platform", "company": "Acme Logistics",
                               "city": "Pune", "country": "India", "hs_linkedin_url": "https://www.linkedin.com/in/asha-rao-example",
                               "hs_additional_emails": "asha.r@example.net", "hs_marketable_status": "false",
                               "lifecyclestage": "lead"}, "101", OLD)
    hs.link("contacts", asha, "companies", acme)
    deal = hs.add("deals", {"dealname": "Acme Logistics - platform pilot", "amount": "1200000", "dealstage": "appointmentscheduled",
                            "pipeline": "default"}, "8001", OLD)
    hs.link("contacts", asha, "deals", deal)
    hs.link("companies", acme, "deals", deal)
    for oid, props in (("2001", {"hs_call_title": "Intro call", "hs_call_body": "<p>Discussed pilot scope</p>",
                                  "hs_call_to_number": "+91 98000 00101", "hs_timestamp": OLD}),
                       ("2002", {"hs_call_title": "Follow-up", "hs_call_body": "<p>Pricing questions</p>", "hs_timestamp": OLD})):
        hs.link("contacts", asha, "calls", hs.add("calls", props, oid, OLD))
    hs.link("contacts", asha, "emails", hs.add("emails", {
        "hs_email_subject": "Re: pilot", "hs_email_text": "Hi, happy to talk next week. Asha", "hs_email_direction": "INCOMING_EMAIL",
        "hs_email_headers": '{"from":{"email":"asha.rao@example.com"}}', "hs_timestamp": OLD}, "2101", OLD))
    hs.link("contacts", asha, "meetings", hs.add("meetings", {"hs_meeting_title": "Pilot kickoff", "hs_meeting_body": "Agenda",
                                                             "hs_timestamp": OLD}, "2201", OLD))
    hs.link("contacts", asha, "tasks", hs.add("tasks", {"hs_task_subject": "Send pilot proposal", "hs_task_status": "COMPLETED",
                                                       "hs_timestamp": OLD}, "2301", OLD))
    hs.link("contacts", asha, "notes", hs.add("notes", {"hs_note_body": "<div><p>Met at a meetup, interested in the pilot.</p></div>",
                                                       "hs_timestamp": OLD}, "3000", OLD))
    # Outrider writes the prospect's reply into a note on the COMPANY, and a task to the owner (see the HubSpot data trace).
    # Neither is linked to the contact: only a text search finds them, and the rest of the text belongs to the company.
    hs.link("companies", acme, "notes", hs.add("notes", {"hs_note_body":
        "<div><p>Reply received on play <b>pilot-q3</b>:</p><p>Thanks, let's talk next week.</p>"
        "<p>-- Asha Rao<br>Head of Platform, Acme Logistics<br><a href=\"mailto:asha.rao@example.com\">asha.rao@example.com</a>"
        " | +91 98000 00101</p><p>Account is still a fit for the Q1 wedge.</p></div>", "hs_timestamp": OLD}, "3001", OLD))
    hs.link("companies", acme, "tasks", hs.add("tasks", {
        "hs_task_subject": "Reply from prospect at Acme Logistics",
        "hs_task_body": "Reply from asha.rao@example.com. Set the email opt-out in HubSpot if needed.",
        "hs_task_status": "NOT_STARTED", "hs_timestamp": OLD}, "3002", OLD))

    # --- Bhavin: shares Asha's phone ----------------------------------------------------------------------------------
    bhavin = hs.add("contacts", {"email": "bhavin.soni@example.org", "firstname": "Bhavin", "lastname": "Soni",
                                 "phone": "98000 00101", "company": "Borealis Foods"}, "102", OLD)
    hs.link("contacts", bhavin, "companies", boreal)
    hs.link("contacts", bhavin, "calls", hs.add("calls", {"hs_call_title": "Switchboard call", "hs_timestamp": OLD}, "2003", OLD))

    # --- Dina: mentions Asha by first name only ---------------------------------------------------------------------
    dina = hs.add("contacts", {"email": "dina.shah@example.com", "firstname": "Dina", "lastname": "Shah",
                               "company": "Acme Logistics"}, "103", RECENT)
    hs.link("contacts", dina, "companies", acme)
    hs.link("contacts", dina, "notes", hs.add("notes", {"hs_note_body": "<p>Dina was introduced by Asha from the platform team.</p>",
                                                       "hs_timestamp": RECENT}, "3003", RECENT))

    # --- Meera: mixed-case address ------------------------------------------------------------------------------------
    meera = hs.add("contacts", {"email": "Meera.Iyer@Example.COM", "firstname": "Meera", "lastname": "Iyer",
                                "company": "Kestrel Labs"}, "104", RECENT)
    hs.link("contacts", meera, "companies", kestrel)
    hs.link("contacts", meera, "notes", hs.add("notes", {"hs_note_body": "<p>Asked for a demo.</p>", "hs_timestamp": RECENT}, "3004", RECENT))

    # --- Kiran: volume ----------------------------------------------------------------------------------------------
    kiran = hs.add("contacts", {"email": "kiran.busy@example.com", "firstname": "Kiran", "lastname": "Busy",
                                "company": "Kestrel Labs", "mobilephone": "+91 97000 00505"}, "105", OLD)
    hs.link("contacts", kiran, "companies", kestrel)
    for n in range(520):
        hs.link("contacts", kiran, "calls", hs.add("calls", {"hs_call_title": f"Dialler attempt {n + 1}", "hs_timestamp": OLD},
                                                  str(10000 + n), OLD))
    for n in range(130):
        hs.link("companies", kestrel, "notes", hs.add("notes", {
            "hs_note_body": f"<p>Weekly digest {n + 1}: kiran.busy@example.com opened the email.</p>", "hs_timestamp": OLD},
            str(20000 + n), OLD))

    # --- Farid: only a secondary address ----------------------------------------------------------------------------
    farid = hs.add("contacts", {"email": "farid@kestrel.example.com", "firstname": "Farid", "lastname": "Khan",
                                "hs_additional_emails": "farid.khan@example.net;fk@example.org", "company": "Kestrel Labs"},
                   "106", OLD)
    hs.link("contacts", farid, "companies", kestrel)
    hs.link("contacts", farid, "calls", hs.add("calls", {"hs_call_title": "Discovery", "hs_timestamp": OLD}, "2004", OLD))

    # --- Old lead: already in the recycling bin ---------------------------------------------------------------------
    old = hs.add("contacts", {"email": "old.lead@example.com", "firstname": "Old", "lastname": "Lead"}, "107", OLD)
    hs.objects["contacts"][old].update(archived=True, archivedAt="2026-12-01T00:00:00.000Z")

    # --- Background: 40 unrelated people so searches are not trivially small --------------------------------------
    first = ["Arjun", "Kavya", "Rohan", "Sana", "Vikram", "Neha", "Ishaan", "Pooja", "Tara", "Yash"]
    last = ["Mehta", "Nair", "Bose", "Kapoor", "Reddy", "Joshi", "Das", "Pillai"]
    companies = [acme, boreal, kestrel]
    for n in range(40):
        f, l_ = rnd.choice(first), rnd.choice(last)
        cid = hs.add("contacts", {"email": f"{f.lower()}.{l_.lower()}{n}@example.org", "firstname": f, "lastname": l_,
                                  "phone": f"+91 99{rnd.randint(10000000, 99999999)}"}, str(400 + n), OLD)
        hs.link("contacts", cid, "companies", rnd.choice(companies))
        if n % 3 == 0:
            hs.link("contacts", cid, "notes", hs.add("notes", {"hs_note_body": f"<p>Spoke to {f}; not now.</p>", "hs_timestamp": OLD},
                                                    str(30000 + n), OLD))
