# HubSpot data trace (DPDP review), 2026-12-16

Technical code review, not legal advice. Read only. Repos: local copies at
~/Desktop/outrider-review-1797421303/outrider (paths below relative to `internal/`),
~/Desktop/dpdp-audit-saas-cp, ~/Desktop/agent-factory-audit-1797421027/repo.
No secret values were printed.

## Where HubSpot appears
- **outrider**: the only code that reads/writes HubSpot. Client: `hubspot/*.go` (CRM v3/v4 objects, properties, associations, notes, tasks).
- **saas-cp**: infra only. `service/instances/tenant-mgmt.json:71` and `stack.json:99-103` give the `tenant-mgmt` service a HubSpot private app token. The tenant-mgmt source code is NOT in this repo, so what product signup sends to HubSpot is unknown.
- **agent-factory**: no HubSpot references.

## 1. Fields sent to / read from HubSpot (CONFIRMED)
- **New contacts** (`contacts/plan.go:241-262`): firstname, lastname, jobtitle, LinkedIn profile URL, city, state, country, work email (only Apollo "verified"), `hs_marketable_status=false`, plus Outrider role props. Apply step checks a new contact was not created as marketing (`contacts/apply.go:381-382`).
- **Custom contact props** (`contacts/props.go:17-33`): outrider_buying_role, decision_maker, message_track, infra_function, level (seniority), side (US/IN/other), role_basis, role_confidence, role_start_date (from Apollo), last_verified, contact_source, contact_key (normalized LinkedIn URL), buying_group, etc. These are profiling inferences about individuals.
- **Contacts read** (`contacts/sources.go:185-186`): name, email, jobtitle, owner, hs_marketable_status, lifecyclestage, city/state/country, LinkedIn. Plays read `hs_email_optout`, bad-address and hard-bounce fields (`plays/audience.go:22`).
- **Companies** (`snitcher/upsert.go:42`): name, domain, icp_fit_v3, wedge, research date/source, snitcher_* web-visit stats (sessions, pageviews, pages viewed, time on site, first/last seen). Company-level.
- **Notes and tasks** (`plays/poll.go:470-495`): on an email reply, the prospect's **reply text** is written into a HubSpot note on the company, and a task to the owner.
- **Not found**: no forms API, no deals writes, no lifecycle writes, no `hs_legal_basis` / consent / subscription-type APIs anywhere.

## 2. Sources feeding HubSpot
| Source | How collected | Person data? | Consent/notice in code |
|---|---|---|---|
| Apollo | API: `mixed_people/api_search`, `people/bulk_match`, `organizations/enrich` (`apollo/apollo.go:37,40`; `apollo/organizations.go:14`). Personal emails and phones explicitly not revealed (`apollo/apollo.go:379-380`) | Yes: name, title, work email, LinkedIn, location, role start date | None |
| Snitcher | API, company-level website visitor ID | Company only (CONFIRMED for writes) | None found |
| RB2B | **Scrapes the RB2B web dashboard** through a logged-in browser driven by the `bx` CLI (`connectors/rb2b.go:13-16,84-104`). Reads company, location, last seen, referrer, pages; never clicks "Reveal". Code comment says "RB2B consent sign-off is still open" | Visit records of identified people (masked on free plan); stored in `rb2b_visits` | None; flagged open by the team itself |
| LinkedIn Ads | API, read only, MEMBER_COMPANY pivot (`connectors/linkedin.go:14,131`) | Company only | n/a |
| TheirStack | API, job postings and company data (`connectors/theirstack.go`, `sources/theirstack.go`) | INFERENCE: company level | n/a |
| Exa | Web search + page reads to map names to domains and research companies (`connectors/exa.go:15`; `connectors/exa_v2.go:81`; `research/gaps.go:231-245`) | INFERENCE: company pages; can read any URL incl. public pages used as "evidence" for role basis (`contacts/props.go` role_basis "evidence") | None |
| Desk upload | CSV/XLSX of **companies** (`desk/upload.go:165-172`) | No person columns | n/a |
| Web forms / product signup | Not in these repos. saas-cp tenant-mgmt has a HubSpot token | Unknown | Unknown |

## 3. Onward from HubSpot (CONFIRMED)
- **Smartlead**: plays read HubSpot contacts and push email, first/last name, company, website and up to 200 custom fields of play text (`plays/nurture_send.go:978`; `smartlead/client.go:476-483`). Adds honour Smartlead's global block, unsubscribe and bounce lists (`smartlead/client.go:514-515`).
- **Slack**: daily hot alerts and summaries to #outrider (`daily/hotalerts.go:83`). INFERENCE: mostly account-level lines; not checked line by line for person names.
- **Anthropic (LLM)**: reply bodies (from earlier outrider review).

## 4. Opt-out handling
- **HubSpot -> Smartlead (CONFIRMED)**: contacts with `hs_email_optout=true` are skipped at enrolment (`plays/audience.go:133,286`) and polled for active enrolments, then stopped in every play (`plays/nurture_poll.go:169-193`).
- **Smartlead -> HubSpot (GAP, CONFIRMED)**: an unsubscribe in Smartlead stops the person in all Outrider plays and marks them never-email (`plays/journey_events.go:133-134`), but HubSpot is **not** updated. A task asks a human to "set the email opt-out in HubSpot if needed" (`plays/poll.go:471`). Other HubSpot senders (marketing emails, SDRs) can still email the person until someone does that.
- Outrider deliberately uses pause, not Smartlead's global unsubscribe (`smartlead/client.go:634-636`), so a withdrawal in one place does not propagate by itself.
- No erasure path for a person across HubSpot, Smartlead, Mongo and Apollo caches (from earlier review).

## 5. Scraping
- RB2B dashboard scraping through a logged-in browser (above) is the one clear case of screen-scraping data about identified individuals.
- Exa reads web pages; LinkedIn profiles are not fetched directly in code found. LinkedIn URLs come from Apollo.

## DPDP pointers (for counsel)
- s.5/s.6: contacts are created from Apollo with no notice to the person and no consent record; `hs_marketable_status=false` limits HubSpot marketing email but Smartlead cold email still goes out. Basis would have to be something other than consent, which is for counsel.
- s.6(4)-(6) withdrawal: Smartlead unsubscribe does not reach HubSpot automatically.
- s.8(2): Apollo, Snitcher, RB2B, Exa, TheirStack, Smartlead, HubSpot, Anthropic, Slack all receive or supply personal data; contracts not determinable from code.
- Profiling props (seniority, decision maker, side=IN) stored on individuals.

## Could not determine from code
- What tenant-mgmt (product signup) sends to HubSpot; any website/demo forms or HubSpot embedded forms; HubSpot workflows, lists, subscription types and consent settings configured in the HubSpot UI; manual CSV imports into HubSpot; deals pipeline; Zapier/other integrations; data retention in HubSpot; DPAs with vendors.
