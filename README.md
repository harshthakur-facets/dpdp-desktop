# Erasure Desk (first slice)

A standalone, local tool for DPDP data requests. It **uses mock data only**: requests come in by the dashboard
or an email read from the DPO mailbox, it searches a fake HubSpot, and it walks through verify, approve, erase, re-check and close,
with an audit log. Nothing here talks to real systems.

## Run it (macOS)

```bash
cd ~/Desktop/erasure-desk
python3 -m venv .venv            # once: makes a private Python environment
source .venv/bin/activate        # every time you open a new terminal
pip install -r requirements.txt  # once
uvicorn app.main:app --reload    # start the app
```

Open http://127.0.0.1:8000 and leave Terminal open while you use it. Stop it with Ctrl+C.

## Try the full flow (all mock, nothing real is touched)

1. **Find a person** (the box at the top of the home page): type `asha.rao@example.com` and click **Search all stores**. One
   click creates the request and searches every connected store at once, then shows the results: 4 HubSpot records
   (contact, call, linked note, and a company note that mentions her), 8 Praxis records (sessions, a file, memory,
   feedback, account, membership, and a gateway audit row), 4 Smartlead records (lead and emails) and 4 ClickUp records
   (comments, an assignment, a mention), with a count per store, weaker "possible" matches left unticked, and a box
   saying what the search cannot see. Searching only reads, so it needs no identity check. (A request can also come from
   **Check mailbox now**, which reads the sample emails in `mock_data/inbox`.)
2. **Erase this person's data…** switches the look-up to an erasure request and searches again at once (the plan now says
   HOLD, delete or redact per record). A look-up only shows the person what is held.
3. **Mark identity checked**: say how you checked it is really her. This is needed before anything is held, deleted or
   handed over (approving an erasure, closing a look-up), never for searching. It can be done before or after the search.
4. **Hold to approve**: tick the records and read the plain summary above the button: how many will be **held** (locked
   and kept in their system until a date, then deleted automatically: *not deleted today*), how many **deleted now**, how
   many **redacted now** (the person's email and phone cut out, the record stays), and how many left untouched. The
   button's own label says the same ("Hold to lock 15 records between 1 Jun 2027 and 21 Dec 2027 (nothing deleted today)").
   Next to it is the one identity field ("how do you know this is the person?"; prefilled with a suggestion when every
   ticked record is an exact match; the button reads "Check identity first" and stays off until it is filled, unless
   identity was already recorded). Enter your name once (it is remembered for the day), then **press and hold the
   red button for 2 seconds** (mouse, touch, or the Space or Enter key; releasing early cancels). Nothing is typed. If you
   can't hold, "Confirm with a checkbox instead" does the same. You can't approve your own request.
5. **Erase (mock)**: runs straight after the hold. It takes her records out of active use and keeps a restricted copy for 1 year from when each was last processed (DPDP Rule 8(3)), redacts her out of the shared company note, holds the audit row until 2027-06-01 with her email replaced by a keyed hash, searches again to prove she's gone, and adds a hashed suppression entry.
6. **Close request**.

**Reset mock HubSpot data** on the home page puts the fake data back.

**Repo scans** in the top bar runs three read-only scanners over the local repo copies on your Desktop:
personal data fields and Mongo collections (the data map), third-party vendors and key names (sub-processor list),
and TTL and retention settings compared with the 1-year log rule. Change which folders it reads with
`ERASURE_DESK_REPOS="path1:path2" uvicorn app.main:app --reload`.

## The DPO mailbox flow: automatic up to the final click

You only receive the email. The tool reads it and does everything except the last step, which a named human must take.

1. **Read** the mailbox (read-only; sample emails in `mock_data/inbox` until you connect a real one). Auto-replies are ignored.
2. **Check the sender** was authenticated by the mail server (DMARC, or DKIM and SPF). Spoofed senders, requests on behalf of someone else,
   emails listing other addresses, or unclear wording go to **Needs a person**, untouched.
3. **Search** every store and **sort** each record by the retention schedule: remove the person from a shared record, or **hold** (every personal record is held: Rule 8(3) keeps it a year)
   (legal retention: locked down, end date calculated from the record's own date).
4. **Wait.** The request page shows the exact plan with a tick per record. Uncertain matches (could be someone else) are unticked.
5. **Final click (human).** Type your name, the person's email and the number of records you ticked. The plan is fingerprinted.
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

Run the tests: `pytest -q` (44 tests).

## Optional upgrades

- **Names in free text (Presidio).** `pip install presidio-analyzer` then `python -m spacy download en_core_web_sm`.
  Without it the app still runs and finds only emails and phone numbers. **Repo scans > Scan notes for personal data** shows which engine ran.
- **Claude reads DPO emails.** `export ERASURE_DESK_USE_CLAUDE=1 ANTHROPIC_API_KEY=...` before starting. The email is masked first and Claude only suggests; it is off by default.
- **Real Praxis Mongo.** Set `PRAXIS_MONGO_URI` (use a read-only user first). Searching works. Erasing stays blocked until you also set `ERASURE_DESK_ALLOW_REAL_ERASE=1`.
  Set `ERASURE_DESK_PSEUDO_KEY` to a secret value before pseudonymising real audit rows.

See `NOTICE.md` for what came from Facets code and which open-source tools.

## How it is laid out

| Path | What it does |
| --- | --- |
| `app/main.py` | Web pages and buttons (FastAPI) |
| `app/db.py` | SQLite tables: requests, found records, append-only audit log. 90-day deadline clock |
| `app/discovery.py` | Runs every connector for a request and saves the results |
| `app/intake.py` | Reads an email: sender, subject, access or erasure, authentication, on-behalf-of wording |
| `app/mailbox.py` | Reads the DPO mailbox (read-only IMAP, or sample emails) |
| `app/automation.py` | The automatic path from email to closed request, and the rules for when a person must step in |
| `app/erasure.py` | Verify, approve (human final click), erase with safety checks, wide re-check, suppression, close |
| `app/retention_policy.py`, `app/holds.py` | Retention periods and the timer that deletes held records |
| `app/scanners/` | Read-only repo scanners: personal data, vendors, retention |
| `app/connectors/base.py` | The shape every connector follows (`discover()` returns pointers + hashes, never values) |
| `app/connectors/hubspot_mock.py` | HubSpot connector reading `mock_data/hubspot.json` |
| `app/connectors/smartlead_mock.py`, `clickup_mock.py` | Mock Smartlead (leads, emails) and ClickUp (tasks, comments) |
| `app/data_map.py` | The data map and open decisions, shown on the **Data map** page |
| `app/connectors/praxis_mongo.py` | Praxis (agent-factory) Mongo: sessions, memories, files, feedback, audit rows, users. Fake Mongo in mock mode |
| `app/pii.py`, `app/assist.py` | Presidio personal-data finder; optional Claude email triage |
| `app/vendored/`, `NOTICE.md` | Code copied from Facets or other projects, with sources |
| `app/templates/` | HTML pages |
| `mock_data/hubspot.json` | 5 fake people, with calls and notes |
| `tests/` | Tests for the request flow, email intake and scanners |

The database is the file `erasure_desk.db`, created on first run. Delete it to start fresh.

## The desk never sends email

The desk only **reads** the DPO mailbox (IMAP, read-only: nothing is marked, moved, deleted or sent) and never composes or
sends mail from anywhere. The "DPO email" page, where an email could be pasted in by hand, was removed from the web UI
on 2026-12-21, with its route and template. Requests come in through the mailbox poll or **New request**. The suppression
list holds hashes only. A test (`tests/test_no_email_sending.py`) fails if any app module imports a mail-sending library
or calls a send function, or if a route named send, compose or reply appears. Replies to the requester are written and
sent by a person outside the desk.

## Safety rules for this project

- Read-only. Connectors must set `read_only = True`; discovery refuses any other.
- Findings store a pointer and a short hash, never the person's data.
- The audit log only accepts new rows; SQLite triggers block edits and deletes.
- Keep keys in a local `.env` file (ignored), never in code. None are needed in mock mode.
- This folder is separate from saas-cp, agent-factory and outrider. Don't copy it into those repos.

## Next steps (from the design doc)

1. Swap the mock for a read-only HubSpot token or sandbox (same `discover()` shape).
2. Turn the mock ClickUp and Smartlead connectors into real read-only ones.
3. Run Bearer CLI over the repo copies and show its report.
4. Read the dpo@facets.cloud mailbox automatically instead of pasting.
5. A self-service "remove my data" page with an email one-time code.


## Data map detail

The data map page (`/data-map`, source `app/data_map.py`) holds one short entry per store. Longer findings behind an
entry go in `docs/data-map-detail.md`, same v/i/u marks. It has the website, forms and tag audit (2026-12-21).

## Ad platforms: LinkedIn, Meta, Google, OpenAI (`app/ad_audiences.py`)

What the person who runs the ads said (2026-12-21): ads run, or ran, on LinkedIn (about a month, still running), Meta,
OpenAI (about 7 days, shut) and Google (about 10 days, shut), two campaigns each (India, US). They target high and medium
ICP-fit **accounts** from Outrider's research, with a department and seniority filter. The audiences are **static
company lists** exported from HubSpot and uploaded once; no refresh. An earlier campaign used a dynamic list synced to
HubSpot (company or contact based: unknown). No names, emails or phone numbers are held in the platforms, only aggregate
clicks and per-company impressions. There is no opt-out procedure and nobody has asked.

So the ad platforms should hold nothing personal about one person, and the desk keeps the check light but real, in case
a contact-based list is ever found. No ad account is connected. On an erasure:

1. **HubSpot source list.** If a contact-based HubSpot list feeds ads, the person's contact is taken off it before any
   record changes (automatic where the connector supports it; the live HubSpot connector cannot yet, so the task stays
   open). With company lists only, a person records **Company lists only**.
2. **One tracked task per platform** (LinkedIn, Meta, Google, OpenAI) on the request page. The usual answer is
   **Company lists only**: check that the person's company is on an uploaded list, and that no list holds names, emails
   or phones. If a contact-based list turns up, remove the person and record **Done** (that needs the source step
   first). **Not applicable** if there is no campaign or account.
3. **No close while a task is open.** Each task is recorded by a named person with a short note (no email addresses), and
   appears in the report.

Separate from any one person, the uploaded company lists are still on each platform: the Google, OpenAI and Meta
campaigns are shut, so those lists can be deleted now, and LinkedIn's when its campaign ends. This is listed as a decision
in the data map. Unknown and not covered by that conversation: the old dynamic list, pixels and RB2B (see the website
audit), where the export file sits, and how OpenAI removes anything.

Platform limits worth knowing if a contact-based list is found: Google website remarketing lists cannot remove one person
(membership ends with the list's duration, max 540 days); LinkedIn contact-list audiences must be re-uploaded without the
person; Meta and Google Customer Match can remove one person.

## Held records are always tracked

Every record that ends "held" is in the holds table with an end date, even when its store cannot lock it. HubSpot cannot
tag a note, call, email, meeting or task as held (in full mode; in minimal mode they are cut down, which is their lock):
those records stay in HubSpot exactly as they are, still visible, marked "not locked in the store" in the holds table
(`restricted = 0`) and in the plan ("It cannot be locked in hubspot"), and the hold timer deletes them on their date, or
records a manual task if its connector cannot delete. A test fails if any held item is missing from the holds table.
The end date is one year after the record's own date (Rule 8(3), schedule v3), so records of the same person can end on
different days; a record whose year is already up says so and is deleted as soon as the timer runs.

## Locked vault (held records)

Records held under legal retention are sealed: discovery skips them and the Held records page shows only a pointer.
To look at one, open **Locked vault**, file a request (who, legal basis with a reference, the minimum fields, hours of access, max 72).
A vault approver then approves or denies, and may narrow the fields but never widen them. An approved read shows only the allowed fields,
only to the person who asked, until it expires. Every request, decision and read goes to the audit log (fields named, never values).

Roles are set with environment variables. `ERASURE_DESK_VAULT_APPROVERS` lists the higher authority (empty means nobody can release).
The DPOs in `ERASURE_DESK_APPROVERS` cannot approve releases, nobody can approve their own request, and the person who approved a record's erasure cannot release it.

## Real HubSpot connector (sandbox first)

`app/connectors/hubspot_live.py` talks to HubSpot's documented CRM API (v3 objects and search, v4 associations, account-info).
It has only been tested against a fake HubSpot, never a real account. Switch it on with `ERASURE_DESK_HUBSPOT=live`.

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

## Getting a free HubSpot test account (sandbox)

Researched 2026-12-21 from HubSpot's developer docs (account types, configurable test accounts, the legacy private app
sunset changelog, account service keys). Nothing has been signed up for; do these steps yourself. HubSpot changes these
screens often, so check each step against what you see.

**Which kind.** A *developer test account* is free and is what this tool needs. A *standard sandbox* (a copy of your
real account's setup) needs an Enterprise subscription, so it is not the route here. Test accounts cannot sync data with
any other account, so nothing from Facets' real HubSpot can leak in or out.

1. **Get a standard HubSpot account to create it from.** Any HubSpot account works, including a free one you sign up for
   with your work email. Use a personal free account rather than Facets' production portal if you are not a super admin
   there or would rather keep the test far from it. Separate "app developer accounts" are no longer needed (HubSpot moved
   them into standard accounts in March 2026).
2. **Create the test account.** In that account: *Development > Testing > Test accounts > Create developer test account*,
   give it a name (for example "erasure-desk-sandbox"), Create. Or with the HubSpot CLI (8.3.0 or later):
   `hs test-account create`. Up to 10 per account; every hub is on an Enterprise trial unless you customise it.
3. **Keep it alive.** A test account expires after 90 days with no API calls. Running the desk against it counts; it can
   also be renewed from the Test accounts page (*Actions > Renew*, within 30 days of expiry).
4. **Note its account (hub) id.** The CLI prints it on creation; in the UI it is in the account menu. This is the value
   for `ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID`. The desk double-checks it with `GET /account-info/v3/details` before any
   write and refuses if the token belongs to a different account.
5. **Get a token inside the test account.** Log into the test account, then *Development > Keys > Service keys > Create
   service key* (needs super admin or "Developer tools access"; one changelog names the path *Settings > Integrations >
   Service Keys*). Add the scopes in "Scopes to ask HubSpot for" below (start with only the three `.read` scopes), create,
   then *Show* and copy the key. Creating new legacy private apps was switched off in autumn 2026 (28 Sept for new
   accounts, 26 Oct for existing ones), so a service key is the way. HubSpot's docs do not say outright that service keys
   work in test accounts: if the menu is missing there, that is the first thing to report back.
6. **Put some invented contacts in it** (or import `testbed/hubspot_dummy/seed.py`'s people by hand): a contact, a call,
   a note that mentions their address, and a second contact sharing their phone.
7. **Point the desk at it**, read-only first:

```bash
export ERASURE_DESK_HUBSPOT=live HUBSPOT_ACCESS_TOKEN=<the service key>   # never commit it; *token* files are ignored
uvicorn app.main:app --port 8000
```

   Then, once discovery looks right, allow writes to that account only:
   `export ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1 ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID=<the test account id>`.

Still unknown until tried: whether a test account can choose the EU data centre (Facets' production portal is on EU1;
the docs do not say), and whether everything in "What a dummy cannot prove" below behaves as modelled.

## Dummy HubSpot (no account needed)

`testbed/hubspot_dummy/` is a local web server that answers like HubSpot's CRM API. It is seeded with 47 invented people, 3 companies, a deal and about 800 activities.
The real connector talks to it over HTTP through `HUBSPOT_BASE_URL`. Shapes follow HubSpot's API reference and its published OpenAPI specs (read 21 Dec 2026; none of it is copied).

```bash
python -m testbed.hubspot_e2e            # full end-to-end check, about 7 minutes, writes testbed/out/hubspot-e2e-report.md
python -m testbed.hubspot_e2e --quick    # under a minute, skips the 650-record volume case
python -m testbed.hubspot_e2e --chaos 0.1 --strict-tokens   # random 429/502 answers, pessimistic text search
python -m testbed.hubspot_dummy          # just the server on http://127.0.0.1:8899, to click through the app against it
```

To click through the web app against it, run the dummy in one terminal and the app in another:

```bash
export ERASURE_DESK_HUBSPOT=live HUBSPOT_BASE_URL=http://127.0.0.1:8899 HUBSPOT_ACCESS_TOKEN=dummy-sandbox-full
export ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1 ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID=90000001
uvicorn app.main:app --port 8000      # then make a request for asha.rao@example.com
```

What the dummy models: bearer tokens tied to an account id and scopes (401, 403 MISSING_SCOPES), search operators, limits and paging, case-insensitive EQ, archived records hidden from search, 207 batch reads, v4 association paging, and 400 when writing a property that does not exist.
It also models GDPR delete and the blocklist, 429s with HubSpot's headers and no Retry-After, and injected 429/502 errors.

**Found on a real developer test account (21 Dec 2026), now modelled by the dummy:**
- `hs_email_optout` is read-only: writing it fails the whole update with "read only property". The hold now writes only
  the two custom hold fields. The opt-out goes through the communication preferences API
  (`ERASURE_DESK_HUBSPOT_OPTOUT=api`, needs `communication_preferences.write`) or, by default, becomes a tracked manual
  task on the request that blocks closing until a person records it.
- Addresses are stored in lower case.
- Search lags a write by a few seconds, so the connector waits once (`ERASURE_DESK_HUBSPOT_SETTLE_SECONDS`, default 5)
  before the desk's re-check.
- The contact's permanent delete also takes its tasks, so the later delete of that task finds nothing. It is now recorded
  as "already gone", not as a failure.

**Found by the large seeded run on the test account (`testbed/hubspot_live_seed.py`, `hubspot_live_hunt.py`), fixed:**
- An address now only matches as a whole address, in search and in redaction: `priya.nair@example.com` no longer
  matches (or damages) `priya.nair@example.com.au` or `xpriya.nair@example.com`.
- A record type the token cannot read (for example email activities without their scope) no longer blanks the whole
  search. The other types are still searched, the request is flagged "search incomplete" naming what was skipped, and
  approval needs that gap acknowledged. Contacts remain the core: if they cannot be read, the search fails outright.
- Deletes and redactions of activities go 100 at a time (batch archive, batch read + update); contacts still go one by
  one through the permanent GDPR delete. Rate-limited answers back off 1, 2, 4, 8, 10 seconds.

**Weaker matches (added after the first seeded run).** The live connector now also lists these, always as *possible*,
never ticked, never changed unless a person ticks that record. Each has tests against the dummy and an entry in the seed
answer key (`low_only`). Exact-address matching stays strict.

| What | How it is found | What ticking it does |
| --- | --- | --- |
| `+tag` form of the mailbox (`priya.nair+news@` vs `priya.nair@`), on a contact or in text | contact and text search with HubSpot's `*` wildcard, then confirmed as the same mailbox | contact: left to the person; text: the tagged address is cut, only if the record does not hold the exact address |
| Her address inside call and meeting text, and email subjects | text search, whole address only | the address is cut (an exact address is ticked by default, like notes) |
| A note, call, meeting or email holding only her phone number, in any writing (`+91 98000 00222`, `098000-00222`) | phone search of the body, confirmed with the number-aware pattern; skipped, and the plan says so, when the number is on more than 3 contacts | the number is cut. The shared-phone caution is kept in the plan |
| Her address spelled out (`priya.nair at example dot com`, `[at]`, `(dot)`) | the pieces search, confirmed by pattern | the spelled address is cut |
| A note that names her (first and last name) but holds no address | name search of notes; dropped if the note has any address, or is attached to any contact | nothing can be cut by address: it becomes a **manual task** (a person edits it), never a false "redacted" |

**Email bodies cannot be searched.** HubSpot's API refuses a text filter on `hs_email_text` and `hs_email_html` (HTTP 400,
seen on a real account); only the subject can be filtered. Emails linked to the person's contact are still found through
the association. Every plan therefore carries a plain line saying that the bodies of emails *not* linked to the person
cannot be searched through the API and need a manual look in HubSpot. It is a note, not a gap that needs acknowledging.
Every search hit is also read back before it is listed, so records deleted minutes ago (HubSpot's search index lags) are
not planned.

Name-only matches are capped at 25 per request (the plan says how many more there were). The recycling bin is named on
every plan, in the report and on the request page: HubSpot's search cannot see archived records, so a contact or
activity deleted within the last 90 days may still be restorable there. The API can read an archived record by id or list
archived records of one type page by page, but not search them, and has no call to empty the bin early. The desk does not
page through the bin (it can be large and slow); a person checks it by hand.

After an erase, a record that was redacted and now matches only weakly (it still names the person) is not counted as
left over; the existing name check flags it for a person to edit.

**Known gaps still open:** a spelling the patterns do not cover (a number written in words, an address split across
lines), a phone number only in a call's title, and names written differently from the contact's.

**What a dummy cannot prove.** These need the sandbox:
- **API drift.** HubSpot is moving to date-versioned paths (`/crm/objects/2026-09/...`). The connector uses `/crm/v3` and `/crm/v4`, which are still documented, but no retirement date has been checked.
- **Text search.** HubSpot does not publish how it tokenises note text. The connector searches the whole address and its pieces, and confirms every hit against the text. `--strict-tokens` shows the pessimistic case still works, but only a real account proves it.
- **Scopes.** The dummy grants what it is told to. Whether a private app can actually get each scope below, and whether activities really accept the contacts scope, must be checked when creating the app. HubSpot is also steering new private integrations to "Service Keys".
- **What GDPR delete removes.** The dummy follows HubSpot's help page "Understand restorable and permanent contact deletions", read pessimistically: calls and tasks stay unlinked, while notes, emails and meetings that hang only off the contact go. Check this on the sandbox.
- **Whether a second address is blocklisted.** The dummy assumes it is not.
- **Real rate limits.** The dummy uses 100 calls per 10 seconds (Free/Starter) and 5 searches a second. Real limits depend on the plan and are shared with Outrider and every other app on the account.
- **Search lag.** Confirmed on the test account; the connector waits before the re-check, but the dummy has no lag, so whether 5 seconds is always enough is unproven.
- **Things HubSpot keeps that no API reaches:** the recycling bin (90 days), email open and click stats, analytics, and anything in other HubSpot tools.

### Scopes to ask HubSpot for (private app or service key, sandbox first)

| Scope | Why |
| --- | --- |
| `crm.objects.contacts.read` | search contacts; read linked notes, calls, emails, meetings and tasks (HubSpot's reference accepts this scope for activities) |
| `crm.objects.companies.read` | read company associations (company notes are found by text search) |
| `crm.objects.deals.read` | read deal associations |
| `crm.objects.contacts.write` | hold (PATCH), redact notes and tasks, archive activities, GDPR delete |
| `crm.schemas.contacts.write` | create the two hold properties, once (three in minimal mode) |
| `communication_preferences.write` | optional: with `ERASURE_DESK_HUBSPOT_OPTOUT=api`, opt a held contact out of all email by API. Without it, each erasure opens a tracked "opt out of all email" task for a person |
| `crm.schemas.contacts.read` | only for minimal held copies: list contact properties so everything off the whitelist can be cleared |

`GET /account-info/v3/details` needs no extra scope. If HubSpot grants the granular activity scopes to your app, add `crm.objects.notes.read/write`, `crm.objects.calls.read/write` and `crm.objects.tasks.read/write` too. They are harmless if unused.
For a read-only first try, give only the three `.read` scopes. The dummy's `dummy-sandbox-readonly` token shows that writes then fail with a clear 403.

## Try it on a realistic fake dataset (the test bed)

Everything below uses invented people and local files. It does not use the network, a token or a real database, and it
refuses to start if a real token or database address is set in your terminal.

    cd erasure-desk
    source .venv/bin/activate            # the same environment you already use
    python -m testbed.run                # runs the whole flow and prints PASS or FAIL for every check
    python -m testbed.serve              # opens the web page on the same fake data: http://127.0.0.1:8765

`testbed.run` builds about 60 invented people across the five stores and puts 22 DPO emails in a local folder. It reads
them, searches, plans, plays a human who approves, erases, then runs the timer today, a year and a day from now, and
8.5 years from now. It writes one report per request to `testbed/out/` (start with `SUMMARY.md`).

It is built to be awkward: two different people called Asha Rao, a look-alike address that contains hers
(`masha.rao@`), upper-case and `+tag` addresses, a secondary email on an old contact, a phone-only match, a shared
front-desk phone, notes that mention two people, a lawyer writing for a client, a spoofed sender, an HTML-only email, an
auto-reply, an access request, records older than a year, and invoices inside and outside the 8-year period.

Every check compares against an answer key written by the generator. The main one: a record changes only if it belongs to
the requester (held, then deleted on its date) or is a shared record that mentions them (their email and phone are
removed, the rest stays). All other records must stay byte-for-byte identical.

Known limit, shown by the test bed: redaction removes the email address and phone number from shared text, not the
person's name. A note that says "Asha asked..." keeps the first name. Decide with counsel whether that is enough.

## The jumping search (`app/jump.py`)

A request often gives only a fragment: an email, or just a name, a phone or an address. The search starts from every
identifier given, finds records, reads the identifiers on them (another email, a phone, an address, an account id) and
hops on to more records, down several branches. Each record is tagged with the chain of hops that reached it and a score
from 0 to 1 (the weakest hop counts). It only finds and tags. Nothing changes until a person approves the plan.

How it stays safe (hopping too far means deleting the wrong person):

- Strong identifiers expand on their own: an exact email, an account id, a record that belongs to another record.
- Weak identifiers (name, phone, address) only give "possible" records, shown unticked. Pre-ticked means every hop was strong.
- From a trusted record, a weak identifier is followed only to the same person's records. A record with a different
  person's email is a different person, so a shared phone or address never pulls them in.
- A weak value found on more than 3 different people (switchboard, family landline, common name) is not followed at all,
  and the plan says so.
- At most 3 identifier hops and 200 records; if the cap is hit the plan says so.
- The same function builds the plan and re-checks it just before anything changes, so the plan cannot drift.

The review page has a "why is this here?" fold-out on every record that lists the hops with their scores, and the report
shows the same chain for anything not acted on. To give the search more to go on, put lines such as `Name: Jane Doe` or
`Address: 14 Lake View Road, Pune` in the email (or add them on the request). If nothing is found under the sender's
address, the name on the From line is tried as a last resort.

## Guardrails (what the tool refuses to do on its own)

The approval step is a press-and-hold button, not typed confirmation. The page shows the identity text only when an
uncertain match is ticked (or nothing matched the sender's own address), and the second approver only above the bulk
limit (`bulk_limit`, default 50, in settings). The backend refuses all of these the same way whatever the page shows:
no approval without a recorded identity check, only ticked records are ever touched, the approver is a named person other
than the operator, an uncertain match needs a written reason, gaps need acknowledging. The approval is recorded in the
audit log with who approved and how it was confirmed (`hold`, `checkbox` or `typed`); a refused approval is logged too
(`approval_refused`: who tried and why); the erase then re-searches and stops if anything changed. After an erase the page
says what happened in plain words: records are *held, not deleted yet* (and still visible in their systems, restricted)
until their dates, which is why a held record still shows in, for example, the HubSpot connector.


- **Uncertain plans need a written reason.** If nothing matched the sender's own address, or a person ticks an uncertain
  record, the approver must write how they confirmed it is the same person (at least 15 characters). It is kept in the audit log.
- **Search gaps must be acknowledged.** If the search hit its cap, skipped a value found on too many people, or was given a
  name or address that was too short, the review page says so and approval needs a tick on "I understand some records may not be listed".
- **More than 50 records needs a second approver**, a different named person.
- **Names left behind are flagged.** Redaction removes emails and phone numbers, not names. After erasing, every redacted
  text that still contains the person's name is flagged for a person to edit by hand (and the request is marked as needing attention).
- **Longest period wins.** A billing contact record is held as long as the longest invoice kept under it.
- **Freeze for disputes.** Any named person can freeze a held record so the timer will not delete it; only a vault approver can release it.
  The holds page warns about records the timer will delete within 30 days.
- **Matching** handles Gmail dots and `googlemail.com`, and names and addresses in any script (Hindi, Tamil and so on).

Still your decision, not the code's: who counts as a second approver, whether names in free text need a stricter rule, and the numbers (3 hops, 200 records, 3 people, 50 records).

## Settings, backups and the trial period

- **Settings** (`app/settings.py`): the hop limit, record cap, "common value" limit, bulk-approval limit and minimum reason
  length can be changed with environment variables such as `ERASURE_DESK_MAX_JUMPS=4` or a `settings.json` next to this
  file. Each has a hard range, and a value outside it stops the app at start-up instead of switching a check off.
- **Trial numbers** (`python -m app.tuning`): after a few weeks of read-only use, this prints counts only: how often the
  caps were hit and how many "possible" records reviewers ticked at each hop depth. Use it to choose the settings.
- **After a backup restore** (`python -m app.restore`): scans every store for people already erased and opens a new
  erasure request for each, waiting for a person's approval. Nothing is deleted automatically. It matches emails only.
  Erasing now also stores the hash of the owner email on every erased record, not just the sender's address.

## Held copies: full or minimal (`app/minimise.py`)

By default a held record is kept whole, restricted and sealed (`full`). Set `ERASURE_DESK_HELD_COPY=minimal` and a held
personal-data copy is cut down to evidence that it existed and when: its id, dates, links to neighbouring records and a
keyed hash in place of the email. Names, phones, addresses, job titles, message and note text and stored files are dropped.
Invoices and other billing or tax records, and processing-log rows, are never cut down.

Cutting is irreversible, and Rule 8(3) says to retain the data, so `full` stays the default until you decide. Vault reads of a
minimal copy only return the fields that are left. Run `ERASURE_DESK_HELD_COPY=minimal python -m testbed.run` to see it on
the test bed.

**Live HubSpot in minimal mode** (`python -m testbed.hubspot_e2e --minimal-held-copy`, against the dummy only so far). The
connector lists the type's properties, reads the record and clears every filled, writable property not on the whitelist:

- Contacts keep the id, HubSpot's own dates, the email opt-out (HubSpot's read-only flag) and the hold tags. The main email goes into a third custom
  property, `erasure_desk_email_hash`, as a keyed hash (HubSpot's email field only takes a real address); the email,
  secondary emails, name, phone, job title, company, LinkedIn URL and any custom fields are cleared.
- Calls, emails, meetings, tasks and notes linked only to that contact keep their date and links; titles, bodies and
  numbers are cleared, and they become holds the timer deletes. One also linked to another contact is left to a person.
- Two side effects to know: when the contact is GDPR-deleted a year later, HubSpot has no address left to put on its
  blocklist (the Desk's own suppression list still holds a hash), and while it is held, a form submission from the same
  address creates a new contact instead of updating the held one.
- Needs `crm.schemas.contacts.read` (to list properties) in addition to the scopes below. Not yet tried on a real
  account, which has many more properties and may refuse to clear some (for example `hs_additional_emails`).
