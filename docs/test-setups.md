# Test setups

All of them use invented people. Nothing here should ever point at a production system.

## The test desk (one server, all stores, fake people)

python -m testbed.serve_test          # then open http://127.0.0.1:8766

It searches the HubSpot developer test account (live, needs `HUBSPOT_TOKEN` in your terminal) and the local Praxis test
database together, plus the mock stores. Erase really erases the fake data; `--read-only` only searches.
`priya.nair@example.com` is in both HubSpot and Praxis.

## Getting a free HubSpot test account

Researched 2026-12-21 from HubSpot's developer docs (account types, configurable test accounts, the legacy private app
sunset changelog, account service keys). Do these steps in your own HubSpot account. HubSpot changes these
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
weak, flagged, and unticked by the reviewer if not theirs. Each has tests against the dummy and an entry in the seed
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

#### Scopes to ask HubSpot for (private app or service key, sandbox first)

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

## Praxis test database

**Praxis test database.** A real MongoDB on your machine with invented people (needs a `mongod` binary, see
  `testbed/praxis_local.py`): `python -m testbed.praxis_local up`, then `python -m testbed.praxis_hunt --act` to check search
  and erase. `down --wipe` removes it.
  `python -m testbed.praxis_local noise` also loads your local Claude Code logs as other people's records. They hold real
  text, so they stay under `testbed/work` (gitignored); remove them with `noise --clear`.

`mongod` is not in the repo. Install MongoDB Community Server (`brew install mongodb/brew/mongodb-community`, or unpack a download under `testbed/work/mongodb/`), or point `PRAXIS_TEST_MONGOD` at the binary.

## Large HubSpot test data

`python -m testbed.hubspot_live_seed` fills a developer test account with hard cases, and `python -m testbed.hubspot_live_hunt` scores the search against them (`--act` also erases). The token must belong to the account named in `ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID`. `testbed/serve_test.py` defaults to the author's test account id, so set that variable to yours.
