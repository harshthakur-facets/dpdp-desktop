# DPDP implementation at Facets: what to change and who owns it

Dec 17, 2026 · @harsh

## Summary

Facets has about five months, until **13 May 2027**, to make its systems meet India’s DPDP Act and Rules. The biggest work is not paperwork: it is fixing access control on the control plane, setting retention and deletion in every data store, and rewriting a privacy policy that today contradicts how Facets actually handles data.

In plain terms, DPDP asks Facets to do six things for every person whose data it holds: tell them what is collected and why, have a lawful reason (usually consent), keep it safe, delete it when it is no longer needed, report breaches fast, and answer their requests. This doc maps each of those to the Facets systems found in the code and earlier audits.

The ten changes that matter most, in priority order:

1. **Show Rule 6 security safeguards.** Collect evidence for each of Rule 6’s seven safeguards (see Security safeguards).
2. **Rewrite the privacy policy.** It says Facets shares data with no third parties and processes data in India. The code shows a US region (us-east-2) and at least ten vendors.
3. **Decide the role split.** Facets is a fiduciary for its own users, website visitors and prospects, and a processor for what customers put in their environments.
4. **Set retention everywhere.** Logs need at least 1 year, but most stores have no limit and some (Praxis tool logs) delete at 90 days.
5. **Build deletion.** Tenant deletion is a soft-delete flag; nothing is erased from Mongo, S3 versions or vendors.
6. **Fix prospecting.** Outrider builds HubSpot contacts from Apollo and RB2B with no notice, and Smartlead unsubscribes do not reach HubSpot.
7. **Sign or confirm processor contracts** with each vendor (OpenAI, Anthropic, Stripe, HubSpot, AWS, Hotjar, Slack, Apollo, Smartlead and others).
8. **Write a breach runbook** that covers CERT-In’s 6-hour report and DPDP’s 72-hour Board report.
9. **Publish a rights and grievance process** with a named contact and a 90-day response limit.
10. **Gate Hotjar and marketing tracking behind consent.**

This is a technical and research summary, not legal advice. Counsel should confirm the role split, the prospecting basis and the final policy text.

## The law in five minutes

The [DPDP Act 2023](https://www.indiacode.nic.in/bitstream/123456789/22037/2/a2023-22.pdf) sets the duties and the [DPDP Rules 2025](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf) fill in the detail. The Rules were notified on 13 November 2025 and switch on in three steps.

| Date | What starts | Relevance to Facets |
| --- | --- | --- |
| 13 Nov 2025 | Data Protection Board set up on paper | None directly |
| 13 Nov 2026 | Consent Manager registration (Rule 4) | Low; optional for Facets |
| 13 May 2027 | Everything else: notice, security, breach, retention, rights (Rules 3, 5 to 16) | **The deadline to plan for** |

The Act applies to Facets on two counts: Facets processes data in India (staff in Bangalore), and it offers services to people in India even though hosting is in the US (s.3). Key words: a **data fiduciary** decides why and how data is used and carries the legal duties; a **data processor** handles data for a fiduciary under contract (s.8(1), 8(2)).

The duties that drive engineering work:

- **Lawful basis** (s.4, s.6, s.7): consent, or a narrow list of “legitimate uses” such as data a person volunteered for a stated purpose, or employment. There is no general “legitimate interests” ground like GDPR’s.
- **Notice** (s.5, Rule 3): itemised data, purposes, how to withdraw, how to complain.
- **Security** (s.8(5), Rule 6): encryption or masking, access control, logging and monitoring, backups, and keeping logs for one year.
- **Breach** (s.8(6), Rule 7): tell affected people without delay, tell the Board without delay and send a full report within 72 hours.
- **Retention** (s.8(7), Rule 8): erase when the purpose ends or consent is withdrawn, but keep processing logs and related data for at least one year (Rule 8(3)).
- **Rights** (s.11 to 14, Rule 14): access, correction, erasure, grievance, nomination; grievances resolved within 90 days.
- **Penalties** (Schedule): up to Rs 250 crore for weak security, Rs 200 crore for breach-reporting failures, Rs 50 crore for other breaches.

**Enforcement status:** as of 12 November 2026 no Board chairperson or members had been appointed ([PPC Land](https://ppc.land/a-year-after-india-fixed-its-data-board-at-4-members-none-are-appointed/)). In January 2026 MeitY floated cutting the 18-month window to 12 months, but no amendment was notified and 13 May 2027 still stands ([S.S. Rana via Chambers](https://chambers.com/articles/meity-plans-to-cut-short-dpdp-compliance-timeline-and-notify-cross-border-restrictions-for-sdfs), [Emerge Legal tracker](https://emergelegal.in/dpdp-act-tracker/)). A [Removal of Difficulties Order](https://www.scconline.com/blog/post/2026/10/15/dpdp-removal-of-difficulties-order-2026/) in October 2026 only fixed two wording errors.

### Checks on earlier chat answers

The earlier summaries held up. Four points need a correction or a caveat:

- **Marketing basis.** “Consent is the only ground” is right for cold outreach, but s.7(a) can cover follow-up a person asked for, such as a demo request, within the purpose they gave ([Poovayya & Co](https://www.barandbench.com/law-firms/view-point/voluntary-provision-of-data-under-the-dpdp-act)).
- **Publicly available data.** The exclusion (s.3(c)(ii)) is narrower than vendor blogs suggest. It covers data the person made public themselves, and lawyers advise against relying on it for bought or scraped lists ([Spice Route Legal](https://law.asia/publicly-available-data-dpdpa/), [India Briefing](https://www.india-briefing.com/news/india-dpdp-act-publicly-available-personal-data-46899.html/)).
- **Breach timing.** The 72-hour DPDP report sits next to CERT-In’s older 6-hour incident report, which earlier answers did not mention ([Bar & Bench](https://www.barandbench.com/law-firms/view-point/obligations-under-cert-in-and-dpdp-not-a-zero-sum-game)).
- **90 days.** Rule 14 sets 90 days for grievances. PIB’s summary applies it to access, correction and erasure too ([PIB](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)). Plan for 90 days as an outer limit on all requests.

## Where Facets holds personal data

Personal data sits in at least twelve places, all hosted in AWS us-east-2 or with US vendors. The table comes from the saas-cp blueprint (rechecked at commit `3497a83` on 17 Dec 2026), the agent-factory and Outrider code on the Desktop, and the earlier audits.

| System | Personal data in it | Facets’ role | Retention today | Evidence |
| --- | --- | --- | --- | --- |
| Control plane Mongo, one DB per tenant | User names, emails, SSO identities, audit history, release logs | Fiduciary for user accounts; processor for customer config | No limit; tenant delete is a soft flag | `mongo/instances/control-plane.json`, `control-plane.mustache` |
| Mongo daily snapshots | Full copies of the above | Same | About 30 days, 40 copies | `snapshot_schedule/instances/mongo-snapshots.json` |
| tenant-mgmt and billing-service | Signup details, Stripe customer IDs, billing contacts | Fiduciary | No limit found | `tenant-mgmt.json`, `billing-service.json` |
| Praxis / agent-factory (Mongo `aiagents`) | Chat transcripts, memories, tool runs, Slack events | Fiduciary for user data; processor for customer content | Sessions 90 days, deleted sessions 7 days, tool runs 90 days, memories no limit | `utils/env_config.py:161`, `stores/tool_execution_store.py:27` |
| S3 customer-artifacts, state, artifact, deployment-context | Customer files and Terraform state (can hold secrets and endpoints) | Processor | No lifecycle; versioning keeps deleted objects | `s3/instances/*.json` |
| Loki logs and Tempo traces | IPs, emails, request data | Fiduciary | Not configured | `log_collector/instances/loki.json` |
| Config in git | 12 named employee emails in `ADMIN_USER_LIST` | Fiduciary (employee data) | Git history forever | `control-plane.mustache:194` |
| Hotjar on the web app | Session recordings of users’ screens | Fiduciary | Vendor default | `control-plane.mustache:157` |
| HubSpot | Prospects and signups: name, title, work email, LinkedIn, location, inferred seniority and buying role | Fiduciary | No cleanup found | HubSpot data trace |
| Outrider sources (Apollo, RB2B, Smartlead, Exa) | Prospect contact data, website visits, reply text | Fiduciary | No erasure path | HubSpot data trace |
| LLM vendors (OpenAI, Anthropic) | Prompts, chat content, email replies | Fiduciary (they are processors) | Vendor terms | `agent.mustache:69-70` |
| Email and comms (AWS SES, Slack) | Recipient emails, alert text | Fiduciary | Vendor default | `tenant-mgmt.json`, `cross-control-plane.json` |

Not yet looked at: HR and payroll tools, the marketing website forms, support tickets, and the 20 or so high-risk repos in the repo triage (control-plane, tenants-service, billing-service, ses-consumer and others).

## Facets’ role: fiduciary, processor, or exempt

Facets wears two hats, and each system needs to be labelled with one before any other work starts.

- **Fiduciary** (full DPDP duties) for data Facets collects for its own purposes: user accounts and logins, billing contacts, Praxis usage, website visitors, HubSpot and Outrider prospects, job applicants and employees.
- **Processor** (contract duties only) for what customers put into the platform: environment config, Terraform state, customer files, and any end-user data that passes through customer environments. The customer is the fiduciary there, and Facets’ job is to follow the customer’s instructions, keep it secure, help with breaches and delete on exit (s.8(1), 8(2), 8(5)).

**The s.17(1)(d) question.** The Act switches off most duties when a business in India processes personal data of people *outside* India under a contract with a foreign party. Only s.8(1) (responsibility) and s.8(5) (security) still apply ([Act text](https://www.indiacode.nic.in/bitstream/123456789/22037/2/a2023-22.pdf); [FPF](https://fpf.org/blog/the-digital-personal-data-protection-act-of-india-explained/)). This may cover the Bangalore team’s work on foreign customers’ environments, such as the Mercedes-Benz GitHub Enterprise integration in `cross-control-plane.json`. Two things make it unclear for Facets:

1. The contracting party in the privacy policy is Facets Cloud Inc., a Delaware company, while the work happens in India. Whether an intercompany contract counts is a question for counsel.
2. It never covers Indian users or Indian prospects, and does not remove the security duty, so it reduces scope but cannot replace the programme.

**Confirmed by finance (17 Dec 2026):** Facets has two companies. Facets Cloud Inc. (Delaware) bills AWS and GCP Marketplace deals. The Indian company bills migration work and customers that need GST invoices. Both are used often. So the fiduciary can differ per customer, and s.17(1)(d) can only help for US-entity customers if the Indian company does the work under a contract with the US entity. Finance confirmed an intercompany (transfer pricing) agreement exists. Counsel should confirm it covers the services and data handling well enough to rely on s.17(1)(d).

**Significant Data Fiduciary** status (extra audits, DPIAs, India-based DPO) is for large or high-risk processors notified by the government. Nothing suggests Facets will be named, so this doc treats it as out of scope.

**Startup exemption** (s.17(3)) only applies if the government notifies a class of startups. None has been notified, so do not plan around it.

## Privacy notice and consent

The current [privacy policy](https://www.facets.cloud/privacy-policy) needs a rewrite, not a tweak, because three of its statements conflict with the code.

| Policy says | Code shows | Fix |
| --- | --- | --- |
| “We don’t share your data with any third parties” | Data goes to OpenAI, Anthropic, Stripe, HubSpot, AWS SES, Hotjar, Slack, Apollo, Smartlead, a disposable-email API and others | Name each vendor and what it gets, or link a sub-processor list |
| Data is processed in India | Hosting is AWS us-east-2; vendors are US-based | State US hosting and transfers (allowed under s.16 unless a country is blacklisted) |
| Data may come from data brokers and purchased lists | Outrider pulls contacts from Apollo with no notice to the person | Decide whether this continues (see Prospecting) and describe it honestly |

The policy also lacks an effective date, a named grievance contact with a response time, the right to complain to the Data Protection Board, and the right to nominate someone. Rule 3 wants an itemised list of data and purposes that stands on its own. It lists GDPR-style rights (portability, objection) that DPDP does not require; keeping them is fine.

**Where notice and consent must appear in the product:**

- **Signup (tenant-mgmt):** a short notice at the form with a link to the full policy. Account data can rest on s.7(a) (the person volunteered it to get an account), so no consent box is needed for the service itself.
- **Marketing emails:** a separate, unticked opt-in at signup and on website forms, stored with timestamp, form and notice version (s.6(10) puts the burden of proof on Facets).
- **Hotjar:** session recording is not needed to deliver the service, so put it behind a consent banner or turn it off for users who decline.
- **Existing users:** s.5(2) lets Facets keep processing data collected before May 2027, but it must send them the new notice “as soon as reasonably practicable”, for example by email and an in-app banner.
- **Language:** offer the notice in English, with the option of Eighth Schedule languages (s.5(3)). Most B2B SaaS firms start with English and add Hindi; counsel can confirm what is enough.

## Security safeguards (Rule 6)

Rule 6 lists seven minimum safeguards, and failing them carries the largest penalty (up to Rs 250 crore). For each, Facets needs evidence that it is in place. The right column lists what to confirm with the platform team.

**How sure these are:** each row is what the blueprint config in git says, not a test of the live system. Runtime settings in the Facets UI, private networking, or the apps’ own login checks may already close some of them. Treat the list as questions for the platform team to confirm, not as proven holes.

| Rule 6 requirement | What to confirm at Facets |
| --- | --- |
| (a) Encryption, masking or tokens | Encryption at rest is declared for S3 and Mongo; secrets such as `ENCRYPTION_KEY` are stored as secrets |
| (b) Access control | Mongo auth and per-tenant access are set as intended in production |
| (c) Logs and monitoring to detect unauthorised access | Some alert exists for unauthorised access to personal data |
| (d) Backups for continuity | Mongo daily snapshots (about 30 days) cover this |
| (e) Keep logs for 1 year | Loki and audit logs keep 365 days |
| (f) Security terms in processor contracts | Covered in the Vendors section |
| (g) Measures to make sure all of the above is followed | A named owner and a yearly check |

## Retention and deletion

Facets has to satisfy two rules that pull in opposite directions: delete personal data once its purpose ends (s.8(7)), but keep processing logs and related data for at least one year (Rule 6(1)(e), Rule 8(3)). The practical answer is to keep a thin, access-restricted log trail for a year and delete the content itself on schedule.

| System | Today | Target | Change needed |
| --- | --- | --- | --- |
| Loki logs, audit history, CloudTrail | No limit set / not present | 1 year minimum, then delete | Set Loki retention and an S3 lifecycle rule on the Loki bucket |
| Praxis sessions and transcripts | 90 days; user-deleted after 7 days | Keep, but keep a 1-year metadata log (who, when, which tools) | Check whether the 90-day purge also deletes the only processing log |
| Praxis tool-run records | 90-day TTL | 1 year if treated as processing logs | Raise TTL to 365 days or copy to a log store |
| Praxis memories | No limit | Delete with the user’s account or on request | Add to account deletion (`memory_store.delete_for_user` exists) |
| Tenant Mongo DBs | Soft-delete flag only | Hard delete after contract end plus a set grace period | Build tenant hard-delete; drop DB, remove RBAC bindings |
| Mongo snapshots | About 30 days | Fine as is; deleted data ages out of backups in 30 days | Document it in the policy |
| S3 customer-artifacts (versioned) | Old versions kept forever | Expire non-current versions (for example 30 days) | Add lifecycle rule |
| HubSpot and Outrider prospects | No cleanup | Delete inactive prospects (for example after 24 months), keep a hashed suppression entry | HubSpot workflow plus Outrider job |
| Employee emails in git config | In git history | Move to a secret or group alias | Edit config |

**Other laws that set longer minimums.** DPDP lets other laws win (s.8(7)). Invoices and billing records fall under GST (about six years) and the Companies Act (eight years for books of account), and the existing retention schedule already lists these. Those periods still need an accountant’s sign-off.

**Finance’s plan (17 Dec 2026):** keep all customer and vendor invoices from Facets’ five years so far, in two separate drives, for possibly 5 to 10 more years in case a customer or vendor needs them. DPDP allows this if the period and reason are written down. Invoices mostly hold company details, which are not personal data; the personal parts are contact names and emails. Set a fixed period (for example 10 years from the invoice date), limit access to the drives, and note it in the retention schedule.

**CERT-In.** The 2022 CERT-In directions ask body corporates to keep ICT system logs for 180 days within India ([Bar & Bench](https://www.barandbench.com/law-firms/view-point/obligations-under-cert-in-and-dpdp-not-a-zero-sum-game)). Facets’ logs live in us-east-2. CERT-In’s own FAQs say logs may be stored outside India as long as they can be handed to CERT-In within a reasonable time, and that the directions reach any entity serving users in India (\[Khaitan & Co\](https://khaitanco.com/thought-leaderships/Decoding-the-new-CERT-In-Directions:-Government-releases-the-much-awaited-FAQs)). So assume CERT-In applies: keep security logs at least 180 days (the 1-year DPDP rule already covers this) and be able to export them. No India region is needed.

**Unsettled:** Rule 8(3) reads as if all processed personal data, not only logs, must be kept a year. Law-firm summaries mostly describe it as a log rule. Ask counsel which reading to follow before shortening any store below 365 days.

**48-hour warning.** Rule 8(2)’s duty to warn a person 48 hours before purpose-based erasure is written for the large e-commerce, gaming and social platforms in the Third Schedule, so Facets does not need it, though it is good practice for dormant accounts.

## Breach response

Facets has no breach process today, and with no security alerts it may not notice a breach at all. DPDP treats any unauthorised access, disclosure or loss of personal data as a breach, with no minimum size or harm test (s.2(u)).

A runbook should run these steps, with the clock starting when Facets becomes aware:

1. **Detect and triage.** On-call gets the alert, confirms whether personal data is involved, and names an incident lead.
2. **Within 6 hours:** report to CERT-In if it is a reportable cyber incident and CERT-In applies to Facets (see Retention). This is the tightest clock.
3. **Without delay:** send the Data Protection Board a short first notice of what happened (Rule 7(2)(a)).
4. **Without delay:** tell each affected person in plain language what happened, the likely impact, what Facets is doing, what they can do, and who to contact (Rule 7(1)).
5. **Within 72 hours:** send the Board the full report: facts, cause, mitigation, who was responsible if known, remedial steps, and a report on the notices sent (Rule 7(2)(b)). The Board can extend this on written request.
6. **Where Facets is a processor:** tell the affected customer at once, since they are the fiduciary who must report. Customer contracts should promise a time (24 hours is common).
7. **Afterwards:** keep the incident record for at least a year with the logs.

The engineering pieces behind this are the security alerts in the Security section, a contact list of every customer’s security contact, and a template for the person notice and the Board report. Sources: [DPDP Rules, Rule 7](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf); [Bar & Bench on CERT-In overlap](https://www.barandbench.com/law-firms/view-point/obligations-under-cert-in-and-dpdp-not-a-zero-sum-game).

## Rights requests and grievances

Facets needs one published channel for requests and a way to act on them across every system in the data map. Today the policy points to support@ and a named DPO, but there is no process and no way to delete a person everywhere.

- **Publish:** a privacy contact (an alias like privacy@facets.cloud is better than one person’s address), how to make a request, and what ID check is needed (s.8(9), Rule 9, Rule 14(1)).
- **Respond within 90 days at most** (Rule 14(3)), and include the contact in every reply (Rule 9).
- **Access** (s.11): a summary of the person’s data and the list of vendors it was shared with. The data map above is what makes this possible.
- **Correction and erasure** (s.12): for users, edit or delete the account and its Praxis memories, HubSpot record and Stripe customer; for prospects, delete across HubSpot, Smartlead, Apollo caches and Outrider’s Mongo, and keep a hashed suppression entry.
- **Nominee** (s.14): let a person name someone to act for them on death or incapacity. A form field and a note in the record is enough for a company Facets’ size.
- **As processor:** when a customer’s end user asks Facets directly, pass the request to the customer and help them answer it.
- **Track it:** a simple log (date in, identity checked, systems touched, date closed) doubles as proof for the Board.

## Vendors and data leaving India

Every vendor that touches personal data needs a valid contract (s.8(2)) with security terms (Rule 6(1)(f)), and Facets stays liable for what they do (s.8(1)). Most of these vendors publish a standard data processing agreement (DPA) that Facets can accept online; the task is to confirm which ones have been accepted and keep copies.

| Vendor | What it likely receives | Found in |
| --- | --- | --- |
| AWS (us-east-2, SES) | Everything hosted; signup and notification emails | `control-plane.mustache:139`, `tenant-mgmt.json` |
| OpenAI, Anthropic | Praxis prompts and chats; Outrider email replies | `agent.mustache`, `control-plane.mustache` |
| Stripe | Billing contacts and payment data | `billing-service.json`, `control-plane.mustache` |
| HubSpot | Signups and prospects | `tenant-mgmt.json`, Outrider |
| Hotjar | Session recordings | `control-plane.mustache:157` |
| Slack, GitHub, GitLab, Bitbucket, Google | OAuth identities, workspace and repo data | `cross-control-plane.json`, `control-plane.mustache` |
| New Relic, ClickHouse | Telemetry, possibly IPs and user IDs | `stack.json` |
| Disposable-email check API | Signup email addresses | `tenant-mgmt.json` |
| Apollo, RB2B, Smartlead, Snitcher, Exa, TheirStack | Prospect and visitor data | HubSpot data trace |

**Cross-border.** DPDP allows transfers abroad unless the government blacklists a country (s.16, Rule 15). No country has been blacklisted, so US hosting is lawful today; it must be disclosed in the policy. Watch for two things: a blacklist notification, and customers (especially Indian banks under RBI rules) whose own sector rules require data to stay in India (s.16(2)). An `ap-south-1` deployment option would answer both, but is a business decision, not a DPDP requirement today.

**Children.** Facets is a B2B product and does not knowingly serve under-18s. The terms of service should say users must be 18 or over; that avoids the verifiable parental consent duty in s.9.

## Prospecting and outbound email

Outrider, Facets’ outbound engine, is the riskiest part of the business under DPDP, because it builds records about people who never dealt with Facets. The HubSpot data trace found:

- Contacts are created from Apollo with name, title, work email, LinkedIn URL and location, plus Facets’ own inferences (seniority, decision maker, buying role, India or US). There is no notice to the person and no consent record.
- RB2B visit data is read by driving a logged-in browser over RB2B’s dashboard; the team’s own code comment says “RB2B consent sign-off is still open”.
- Prospects’ email reply text is copied into HubSpot notes and sent to an LLM.
- A Smartlead unsubscribe stops Outrider plays but does not set the HubSpot opt-out, so other teams can still email the person.

**What the marketing team confirmed (17 Dec 2026):** contacts come from Apollo (names, work emails and phone numbers) and Exa, and are used for cold emails, calls and messages. HubSpot is the single record for everything, including Outrider, campaigns, events and LinkedIn Ads tracking. When a person asks to be deleted, the team adds a do-not-contact (DND) note and keeps the record. Consent wording, proof of consent and the HubSpot DPA were not covered and are still open.

The DND note is not enough when someone asks for deletion. s.12(3) and s.8(7) require erasing their data. Keeping only a minimal suppression entry, such as a hashed email, is the usual way to make sure they are not contacted again. Two points from the conversation also need correcting: the one-year rule covers processing logs, not the contact record itself, and Apollo deleting its copy does not by itself oblige Facets to delete; the person’s own request does.

**What the law says.** A work email of a named person is personal data, and DPDP has no business-contact exemption. Cold outreach is not a listed legitimate use, so for people in India it needs consent. The public-data exclusion only covers data the person published themselves, and lawyers say not to rely on it for bought lists ([Spice Route Legal](https://law.asia/publicly-available-data-dpdpa/), [India Briefing](https://www.india-briefing.com/news/india-dpdp-act-publicly-available-personal-data-46899.html/)). This area is unsettled: no Board decision or guidance exists yet, and some industry writers think B2B cold email will be tolerated in practice ([ken.so](https://ken.so/cold-email-laws/dpdp-india), a vendor blog, not legal advice). India has no email anti-spam statute; TRAI’s rules cover calls and SMS only.

**What Facets can do, from least to most change:**

1. **Segment by geography.** Outrider already tags `side` (US, IN, other). Be careful here: because the Outrider team works from India, its processing is "within the territory of India" (s.3(a)) even for US contacts, and s.17(1)(d) does not obviously help since Facets' own marketing has no foreign client contract. The legal exposure for US contacts is not zero, though complaints are far less likely. Counsel should decide how to treat them.
2. **For India contacts:** send a first email that works as a notice (who Facets is, where the data came from, a one-click opt-out), stop at the first opt-out, and erase on request. This lowers risk but does not make cold outreach consent-based.
3. **Fix opt-out sync now:** a Smartlead unsubscribe should set `hs_email_optout` in HubSpot automatically and add a hashed entry to a global suppression list checked by every sender.
4. **Stop RB2B dashboard scraping** until the consent question is signed off.
5. **Drop or justify the profiling fields** stored on individuals, and set a retention limit for inactive prospects.
6. **Get vendor contracts** from Apollo, Smartlead and RB2B that say how they sourced the data.

## Roadmap to 13 May 2027

Five months is enough if the security fixes start in January and the policy work runs alongside them.

| Phase | When | Work | Likely owner |
| --- | --- | --- | --- |
| 1. Decide | Late Dec to mid Jan | Confirm role split and s.17(1)(d) with counsel; name a privacy owner; decide Outrider’s India approach | Founders, counsel |
| 2. Stop the bleeding | January | P0 security fixes: Mongo auth, rotate and purge the two secrets, close public admin endpoints; Smartlead to HubSpot opt-out sync | Platform team, Outrider owner |
| 3. Build | February to March | Tenant IAM scoping, security alerts, 1-year log retention, tenant hard-delete, S3 lifecycle, person-level erasure script, Hotjar consent gate | Platform team |
| 4. Paper | February to April | New privacy policy, signup notice and marketing opt-in, sub-processor list, vendor DPAs, customer DPA template, breach runbook, rights-request process | Intern drafts, counsel reviews |
| 5. Prove | April to early May | Send notice to existing users (s.5(2)), dry-run a breach and a deletion request, collect evidence, final legal review | Privacy owner |

After May 2027 the ongoing work is small: a quarterly access review, a yearly check of the data map and vendor list, and handling requests.

## What an intern can own

An intern can own most of the discovery and drafting, which is about half the programme. Production changes to IAM, databases and secrets should be done by the platform team, with the intern tracking them.

- [ ] Turn the data map above into a living register (one row per system: data, role, purpose, basis, location, retention, vendor) and fill the gaps for HR tools, website forms and support tickets.
- [ ] Audit the next five high-risk repos from the triage: control-plane, tenants-service / tenant-mgmt-service, billing-service, ses-consumer, crm.
- [ ] Build the vendor list and check, for each vendor, whether a DPA is accepted and where data is stored.
- [ ] Draft the new privacy policy, the signup notice, and the marketing opt-in text from this doc.
- [ ] Draft the breach runbook and the two templates (person notice, Board report).
- [ ] Draft the rights-request process and a request log.
- [ ] Write the tickets for each P0 to P2 security fix, with file paths, and track them to done.
- [ ] Prototype the Smartlead to HubSpot opt-out sync and a person-erasure script in Outrider, for review.
- [ ] Keep an evidence folder: configs, screenshots, signed DPAs, test runs.

What an intern should not decide alone: the legal basis for prospecting, the s.17(1)(d) reading, whether CERT-In applies, and the final policy wording.

## Status tracker

Each row is one DPDP duty, with what is settled and what is left to verify or act on. Change the status as items close.

| Duty (Act / Rules) | Status | Settled | Left to do | Ask |
| --- | --- | --- | --- | --- |
| Children (s.9) | Done | Facets is B2B and serves no under-18s | Add an “18 or over” line to the terms | You |
| Significant Data Fiduciary (s.10) | Done | Does not apply to Facets | Nothing; watch for notifications | None |
| Cross-border transfer (s.16, Rule 15) | Done | US hosting is allowed | Disclose it in the new policy (Notice row) | None |
| Billing record retention (s.8(7)) | Done | Finance keeps customer and vendor invoices | Fix a period (for example 10 years) and limit drive access to finance | Finance |
| Which entity, and the s.17(1)(d) exemption (s.3, s.17) | Done | Two companies; intercompany agreement exists | Read the agreement once to check it covers the Indian team’s services; manager signs off | You, manager |
| Data map | In progress | saas-cp, Praxis, Outrider and HubSpot mapped; sources are Apollo and Exa | Website forms, signup data sent to HubSpot, HR tools, support tickets | Marketing, HR, support |
| Marketing consent (s.6) | To verify | Contact sources confirmed | Consent wording on forms; is proof of consent stored | HubSpot admin |
| Basis for cold outreach (s.4, s.7) | To verify | DPDP has no B2B exemption | Adopt the default: first email works as a notice, opt-out leads to deletion; manager signs off | You, manager |
| Processor contracts (s.8(2)) | To verify | Vendor list is in this doc | Which DPAs are accepted: HubSpot, OpenAI, Anthropic, Stripe, Hotjar, Apollo, Smartlead | Vendor-contract owner |
| Security safeguards (s.8(5), Rule 6) | To verify | The 7 required safeguards are listed | Evidence for each one | Platform team |
| One-year logs (Rule 6(1)(e), 8(3)) | To verify | Logs must be kept 1 year | Loki retention; Praxis tool logs at 90 days; use the logs-only reading of Rule 8(3) | Platform team |
| Erasure on request (s.8(7), s.12) | Not started | Gap: a DND note is used instead of deletion | Delete plus hashed suppression list; Smartlead to HubSpot opt-out sync; tenant delete | Marketing, platform team |
| Breach response (s.8(6), Rule 7) | Not started | Steps are in the Breach section | Write the runbook and templates, assuming CERT-In’s 6-hour report applies | You |
| Notice and privacy policy (s.5, Rule 3) | Not started | Live policy is the only version (website repo, no newer draft); vendors are fine to use, but the “no third parties” and “processed in India” lines must change | Draft new policy, signup notice and notice to existing users; manager approves | You, then manager |
| Contact, rights and grievances (s.8(9), 8(10), s.11 to 14) | Not started | 90-day outer limit | Privacy alias, request process and log, nominee option | You, manager |

## Sources

Primary law:

- [Digital Personal Data Protection Act, 2023 (India Code)](https://www.indiacode.nic.in/bitstream/123456789/22037/2/a2023-22.pdf)
- [Digital Personal Data Protection Rules, 2025 (MeitY)](https://www.meity.gov.in/static/uploads/2025/11/53450e6e5dc0bfa85ebd78686cadad39.pdf)
- [PIB explainer on the DPDP Rules, Nov 2025](https://static.pib.gov.in/WriteReadData/specificdocs/documents/2025/nov/doc20251117695301.pdf)

Commentary and status:

- [Emerge Legal DPDP tracker, updated 9 Dec 2026](https://emergelegal.in/dpdp-act-tracker/)
- [S.S. Rana via Chambers: proposed timeline cut, Feb 2026](https://chambers.com/articles/meity-plans-to-cut-short-dpdp-compliance-timeline-and-notify-cross-border-restrictions-for-sdfs)
- [SCC Online: Removal of Difficulties Order 2026](https://www.scconline.com/blog/post/2026/10/15/dpdp-removal-of-difficulties-order-2026/)
- [PPC Land: Board appointments, Nov 2026](https://ppc.land/a-year-after-india-fixed-its-data-board-at-4-members-none-are-appointed/)
- [FPF: the DPDP Act explained](https://fpf.org/blog/the-digital-personal-data-protection-act-of-india-explained/)
- [Poovayya & Co on s.7(a) voluntary provision](https://www.barandbench.com/law-firms/view-point/voluntary-provision-of-data-under-the-dpdp-act)
- [Spice Route Legal on publicly available data](https://law.asia/publicly-available-data-dpdpa/)
- [India Briefing on publicly available data](https://www.india-briefing.com/news/india-dpdp-act-publicly-available-personal-data-46899.html/)
- [Bar & Bench on CERT-In and DPDP](https://www.barandbench.com/law-firms/view-point/obligations-under-cert-in-and-dpdp-not-a-zero-sum-game)
- [ken.so on DPDP and cold email (vendor blog)](https://ken.so/cold-email-laws/dpdp-india)

Facets:

- [Facets privacy policy](https://www.facets.cloud/privacy-policy)
- saas-cp blueprint at commit `3497a83`, read only
- agent-factory and Outrider copies on the Desktop, read only
- HubSpot data trace, repo triage, and the saas-cp DPDP audit of 16 Dec 2026 (Desktop)
