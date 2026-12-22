# Connectors and the mailbox

Each store is one file in `app/connectors/`. A connector's `discover()` returns pointers and hashes, never values.

| Store | File | Real or mock | Search | Erase |
| --- | --- | --- | --- | --- |
| HubSpot | `hubspot_live.py` (`ERASURE_DESK_HUBSPOT=live`) | Real HubSpot API. Run on a developer test account only | Contacts by email, second email and phone; linked notes, calls, emails, meetings, tasks; text that quotes the address | Contact: permanent GDPR delete. Activities: archived. Shared notes: address cut out |
| HubSpot (default) | `hubspot_mock.py` | Mock, reads `mock_data/hubspot.json` | Same shape | Changes a local state file only |
| Praxis | `praxis_mongo.py` | In-memory fake Mongo by default; a real MongoDB with `PRAXIS_MONGO_URI` (only a local test database so far) | Users, memberships, sessions, files, memories, feedback, gateway audit rows, command and repository access logs, tool-run errors that quote the address | Deleted at once; log rows held with a keyed hash, or only the address taken out of someone else's row. Real mode also needs `ERASURE_DESK_ALLOW_REAL_ERASE=1` |
| Smartlead | `smartlead_mock.py` | Mock only | Leads and emails | Local state file |
| ClickUp | `clickup_mock.py` | Mock only | Tasks and comments | Local state file |
| Billing | `billing_mock.py` | Mock, not connected by default | Invoices | Held 8 years |

## The DPO mailbox

You only receive the email. The tool reads it and does everything except the last step, which a named human must take.

1. **Read** the mailbox (read-only; sample emails in `mock_data/inbox` until you connect a real one). Auto-replies are ignored.
2. **Check the sender** was authenticated by the mail server (DMARC, or DKIM and SPF). Spoofed senders, requests on behalf of someone else,
   emails listing other addresses, or unclear wording go to **Needs a person**, untouched.
3. **Search** every store and **sort** each record by the retention schedule: remove the person from a shared record, or **hold** (every personal record is held: Rule 8(3) keeps it a year)
   (legal retention: locked down, end date calculated from the record's own date).
4. **Wait.** The request page shows the exact plan with a tick per record. Uncertain matches (could be someone else) are ticked too, but flagged.
5. **Final click (human).** A named person approves on the request page (press and hold the button). The plan is fingerprinted.
6. **Erase.** Searches again first and **stops without touching anything** if a new record appeared or the plan changed. Only ticked records are touched.
   Held records are locked down. If any step fails, nothing is closed and it is safe to repeat.
7. **Verify.** Searches again and scans every field of every store for the person. Anything left fails the request back to review.
8. **Suppress and close.** Only a hash of the email and phone is kept. The **Held records** page shows every held record, its legal basis and
   delete date; a timer deletes it when the date passes, and counsel can extend a hold with a reason.

Connect the real mailbox (read-only IMAP): set `ERASURE_DESK_IMAP_HOST`, `ERASURE_DESK_IMAP_USER`, `ERASURE_DESK_IMAP_PASSWORD`
(for Google Workspace: `imap.gmail.com` and an app password, or forward dpo@facets.cloud to a mailbox you read this way).
Check the mailbox and run the hold timer every minute: `ERASURE_DESK_POLL_SECONDS=60 uvicorn app.main:app`.
Limit who can approve: `ERASURE_DESK_APPROVERS="priya,ravi"`. To replay the demo, delete `erasure_desk.db`.

**Before any real use:** the retention periods in `app/retention_policy.py` are a technical summary and must be confirmed by counsel;
the tool has no sign-in yet, so the approver is whoever types a name; real Praxis erase stays off until `ERASURE_DESK_ALLOW_REAL_ERASE=1`.

Run the tests: `pytest -q` (the 8 in `tests/test_autopilot.py` are older and still look for an old mailbox setting).

## The desk never sends email

The desk only **reads** the DPO mailbox (IMAP, read-only: nothing is marked, moved, deleted or sent) and never composes or
sends mail from anywhere. The "DPO email" page, where an email could be pasted in by hand, was removed from the web UI
on 2026-12-21, with its route and template. Requests come in through the mailbox poll or **New request**. The suppression
list holds hashes only. A test (`tests/test_no_email_sending.py`) fails if any app module imports a mail-sending library
or calls a send function, or if a route named send, compose or reply appears. Replies to the requester are written and
sent by a person outside the desk.

## HubSpot connector

`app/connectors/hubspot_live.py` talks to HubSpot's documented CRM API (v3 objects and search, v4 associations, account-info).
It has been run against the dummy server and a HubSpot developer test account (21 Dec 2026), never a production account. Switch it on with `ERASURE_DESK_HUBSPOT=live`.

| Variable | What it does |
| --- | --- |
| `HUBSPOT_ACCESS_TOKEN` | A private-app token. Read when needed, never stored, printed or logged. Start with read scopes only (contacts, notes, calls). |
| `ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1` | Allows anything that changes data (tag a held contact, redact a note, delete). Off by default. |
| `ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID` | The sandbox's hub id. Before the first change the app asks HubSpot which account the token belongs to and refuses if it differs, so a production token can never change anything. |
| `HUBSPOT_BASE_URL` | Optional, defaults to `https://api.hubapi.com`. |

Discovery is read-only. It looks up contacts by main email, second emails (`hs_additional_emails`) and phone. It also finds the calls, emails, meetings, tasks and notes linked to them, plus notes and tasks whose text quotes the address. Outrider writes a prospect's reply into a company note and an owner task.
Held contacts are tagged with an email opt-out and two custom properties, `erasure_desk_hold` and `erasure_desk_hold_until`. The properties are created automatically before the first hold.
Contacts are deleted with HubSpot's permanent GDPR delete. HubSpot leaves a deleted contact's calls and tasks behind, unlinked, so the connector archives those first. A call or task that also involves another contact is left alone. Archived records stay in HubSpot's recycling bin for up to 90 days.
Not handled yet: a true seal for held records, and the recycling bin, which no search can see.
