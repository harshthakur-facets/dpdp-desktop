# How the desk works

## The pages and the flow

The desk has three pages in the top bar: **Requests** (home), **Held** and **Settings**. Data map, Locked vault and Repo
scans sit under **More**. The tag on the right says **MOCK DATA** or, when HubSpot is connected for real, **LIVE HubSpot,
test account …**.

1. **Home** is one box. Type `asha.rao@example.com` and press **Find** (show what we hold, changes nothing) or **Erase**
   (plan what to hold or delete). Either one searches every store once and opens the request. Below the box is the list
   of open requests, each with a status chip: *not searched*, *needs review*, *ready to send*, *needs a person*,
   *approved*, *held, to close*, *done*. Finished requests fold away under **Finished**.
2. **The request page** opens with a summary: "Found 20 records in 4 stores. Plan: hold 15 between 1 Jun 2027 and
   21 Dec 2027, cut them out of 5. Nothing is deleted today." and the one next step. Records the person cannot be locked
   out of in their store say so ("It cannot be locked in HubSpot, so it stays visible there until then").
3. **Records** has three columns: Record, Why it matched, What happens (each hold says its date and why: a year after the
   record's own date, DPDP Rule 8(3)). Records are grouped by store, one line each, with a Strong, Weak or Namesake
   badge; click a line for details. Every match starts ticked. "What this search cannot see" is one line you can open.
4. **Approve** under the table: the identity field (filled in when every ticked record is an exact match), your name
   (remembered for the day), then **press and hold the red button for 2 seconds** (mouse, touch, Space or Enter; releasing
   early cancels; "Confirm with a checkbox instead" does the same). Extra fields appear only when needed: the second
   approver above 50 records, and "how did you confirm it" only when a possible match is ticked. You can't approve your
   own request. The erase runs straight after: it searches again first and stops if anything changed.
5. **Close request** when the summary says Done.

### Check a record where it lives

Every record line shows its system and ID, with **View**: the record as the system has it right now, read only (each look
is logged). Contacts also have **Open in HubSpot** (other HubSpot records link to the person's contact page; you need to be
signed in to HubSpot). After an erase the line says **Was here**, and **Check it is gone** looks again. Records kept under a
lock are not shown.

### Search by any detail

The one box takes an email, phone, name, ID or profile link, or a mix split by commas. **More details** takes one
`field: value` per line (company, job title, city, linkedin, user_id, contact id, ticket id, or any custom field).

- **Every match starts ticked.** Untick what should not be erased (**Untick all weak** does them in one go).
- Green **Strong**: an email; an exact ID, key or profile link that points at one person; a phone and name on the same record.
- Amber **Weak**, red **Namesake?** / **Shared number?**: a name, phone, company, title or city on its own. A note on how you
  checked them is optional (set `ERASURE_DESK_MIN_REASON=15` to require it).
- When a name matches several HubSpot contacts, only the contacts are listed; search by the right email for the rest.
- Secret-looking values (keys, tokens) are kept only as a hash and a masked form, and are not sent to HubSpot's search.
- Praxis chat text is not searched by detail, only record fields.
- A Praxis tool run (`tool_executions`) has no person field. It is found only if its error text quotes the address.
- Praxis drops command and tool logs after 90 days, even if the desk holds them for a year.

### Held records go into the desk's vault

DPDP Rule 8(3) says to keep a person's data for a year after it was last processed, even after they ask for erasure.
The desk keeps that year's copy itself, so the record leaves HubSpot (and Smartlead, ClickUp, billing) at once:

- On erase, each held record is **copied** (all its fields; a contact's copy also carries its calls, notes, emails,
  meetings and tasks as they were), **encrypted**, written, read back and **checked**, and only then **deleted** from its
  store (a HubSpot contact by permanent GDPR delete, activities by archive). A copy that fails stops the delete of that
  record and says so; a contact is never removed while one of its activities is still there.
- The page says "Moved to the vault until 21 Dec 2027, removed from HubSpot now". **Held** lists every record and where it
  is kept. The hold timer destroys the vault copy on its date; frozen holds stay.
- A copy is only ever shown to a person through a vault request a vault approver grants (**More > Locked vault**). Nothing
  writes it back into HubSpot.
- `ERASURE_DESK_HELD_COPY=minimal` makes the vault copy minimal (ids, dates, links, an email hash); `full` is the default.
- Records a store cannot give up stay held in place, as before: Praxis gateway audit rows, and a HubSpot activity shared
  with another contact.
- **Praxis is different.** Accounts, memberships, sessions, files, memories and feedback are **deleted at once, with no
  copy** (chosen 22 Dec 2026; it departs from the one-year reading of DPDP Rule 8(3) used elsewhere here, so confirm it with
  counsel). Audit rows are still held for a year, with the email replaced by a keyed hash.
  `ERASURE_DESK_HOLD_IN=store` holds everything in place (the old way).
- The key: `ERASURE_DESK_VAULT_KEY` (a Fernet key), or a `vault.key` file created next to the database on first use. Keep
  the key out of backups of the database.
- Records held in place before the vault existed: `python -m app.migrate_holds` lists what would move (changes nothing);
  `python -m app.migrate_holds --apply` copies each into the vault, checks it, then removes it from its store.

**Ad platforms are closed for now**: they hold company-level lists only, so an erasure opens no ad tasks and nothing about
ads blocks closing. `ERASURE_DESK_AD_TASKS=1` turns the old per-platform tasks back on.

Record IDs, match scores, retention classes, the reasons a linked record was found, and the full audit log are under
**Details** at the bottom of the request page. **Report** at the top prints or saves as PDF.

**Settings** lists the connected stores and whether each is mock or live, checks the mailbox, shows the approval rules,
and resets the mock data (never a live store).

## How the search follows identifiers (`app/jump.py`)

A request often gives only a fragment: an email, or just a name, a phone or an address. The search starts from every
identifier given, finds records, reads the identifiers on them (another email, a phone, an address, an account id) and
hops on to more records, down several branches. Each record is tagged with the chain of hops that reached it and a score
from 0 to 1 (the weakest hop counts). It only finds and tags. Nothing changes until a person approves the plan.

How it stays safe (hopping too far means deleting the wrong person):

- Strong identifiers expand on their own: an exact email, an account id, a record that belongs to another record.
- Weak identifiers (name, phone, address) only give "weak" records, flagged on the page. Strong means every hop was strong.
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

## Guardrails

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

## Audit trail

**Audit** in the top bar starts with **Needs action**, then one row per request: email, action taken, who raised it,
date and approval. The arrow opens the details, every step, and every piece of data acted on (which system, what it
contained, what happened), each with who did it and when. **Download CSV** has the same for auditors.

- The log is append-only. Each entry is hashed with the one before it, and each time the check passes the latest hash is
  noted in `<database>.checkpoints`, so edits, removals, inserts and a shortened log show up. Someone who can rewrite
  both files is only caught by comparing with an earlier CSV.
- Entries written before the tamper check existed are sealed when first opened, and the log says so. Per-record lines for
  deleted, redacted and held records from earlier erasures can be appended with
  `audit_view.add_missing_records`, and are marked as added afterwards.
- **Who**: the desk asks for your name before showing anything and records it on every step you take; if a form takes
  another name (approver, vault reader), the entry also says who was at the keyboard. It is not a password sign-in.
  Entries from before this say "no name recorded". The trail notes when one person both opened and approved a request;
  it does not block that unless `ERASURE_DESK_OPERATOR` names the preparer. `ERASURE_DESK_REQUIRE_NAME=0` turns the
  name page off.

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

## Settings, backups and the trial period

- **Settings** (`app/settings.py`): the hop limit, record cap, "common value" limit, bulk-approval limit and minimum reason
  length can be changed with environment variables such as `ERASURE_DESK_MAX_JUMPS=4` or a `settings.json` next to this
  file. Each has a hard range, and a value outside it stops the app at start-up instead of switching a check off.
- **Trial numbers** (`python -m app.tuning`): after a few weeks of read-only use, this prints counts only: how often the
  caps were hit and how many "possible" records reviewers ticked at each hop depth. Use it to choose the settings.
- **After a backup restore** (`python -m app.restore`): scans every store for people already erased and opens a new
  erasure request for each, waiting for a person's approval. Nothing is deleted automatically. It matches emails only.
  Erasing now also stores the hash of the owner email on every erased record, not just the sender's address.
