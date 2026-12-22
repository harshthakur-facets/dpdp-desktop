# Data map

Every place Facets may hold a person's data, and what is known about it. Technical summary, not legal advice.

**40** data stores · **183** facts verified · **78** inferred · **179** unknown

Marks: ✔ verified from code, config or stated by the author · ~ inferred · ? unknown

Generated from `app/data_map.py` (`python -m app.export_data_map`): edit that file, not this one. The website, forms and tag findings are in [data-map-detail.md](data-map-detail.md).

**Contents:** [Overview](#overview) · [Open decisions](#open-decisions) · [Store by store](#store-by-store)

## Overview

### Sales and outreach (outrider)

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [HubSpot CRM](#hubspot-crm) | automatable | hubspot | 5 | 1 | 5 |
| [Smartlead (parked)](#smartlead-parked) | partly automatable | smartlead | 5 | 1 | 5 |
| [Outrider Mongo](#outrider-mongo) | manual for now | - | 5 | 3 | 3 |
| [Outrider GCS bucket (runs, snapshots)](#outrider-gcs-bucket-runs-snapshots) | manual for now | - | 3 | 3 | 5 |
| [Apollo (source)](#apollo-source) | partly automatable | - | 7 | 1 | 3 |
| [Exa](#exa) | manual for now | - | 3 | 3 | 5 |
| [RB2B](#rb2b) | manual for now | - | 8 | 1 | 2 |
| [Snitcher and TheirStack](#snitcher-and-theirstack) | manual for now | - | 8 | 1 | 2 |
| [ClickUp](#clickup) | partly automatable | clickup | 0 | 1 | 10 |

### Praxis (agent-factory)

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [Praxis chats, memories, files, feedback, accounts](#praxis-chats-memories-files-feedback-accounts) | automatable | praxis | 8 | 0 | 3 |
| [Praxis gateway audit (cli_gateway_audit)](#praxis-gateway-audit-cli_gateway_audit) | automatable | praxis | 9 | 1 | 1 |
| [Praxis command and tool logs](#praxis-command-and-tool-logs) | manual for now | - | 9 | 1 | 1 |

### Product platform (saas-cp)

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [saas-cp Mongo (tenant control-plane DBs)](#saas-cp-mongo-tenant-control-plane-dbs) | manual for now | - | 9 | 1 | 1 |
| [billing-service and tenant-mgmt Mongo](#billing-service-and-tenant-mgmt-mongo) | manual for now | - | 8 | 1 | 2 |
| [Tenant registry (customers)](#tenant-registry-customers) | manual for now | - | 10 | 1 | 0 |
| [Mongo daily snapshots](#mongo-daily-snapshots) | manual for now | - | 9 | 0 | 2 |
| [S3 customer-artifacts (versioned)](#s3-customer-artifacts-versioned) | manual for now | - | 7 | 3 | 1 |
| [S3 Terraform state, artifact, deployment-context](#s3-terraform-state-artifact-deployment-context) | manual for now | - | 5 | 5 | 1 |
| [AWS Secrets Manager (per tenant)](#aws-secrets-manager-per-tenant) | manual for now | - | 4 | 4 | 3 |
| [Loki logs and Tempo traces](#loki-logs-and-tempo-traces) | manual for now | - | 6 | 3 | 2 |
| [saas-cp config in git (employee emails)](#saas-cp-config-in-git-employee-emails) | manual for now | - | 8 | 2 | 1 |

### Vendors and processors

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [Anthropic, OpenAI, Bedrock](#anthropic-openai-bedrock) | manual for now | - | 4 | 1 | 6 |
| [Stripe](#stripe) | manual for now | - | 5 | 2 | 4 |
| [Hotjar](#hotjar) | manual for now | - | 1 | 3 | 7 |
| [AWS SES and ses-consumer](#aws-ses-and-ses-consumer) | manual for now | - | 2 | 2 | 7 |
| [Google OAuth, GitHub, GitLab, Bitbucket apps, disposable-email check](#google-oauth-github-gitlab-bitbucket-apps-disposable-email-check) | manual for now | - | 4 | 2 | 5 |
| [Slack (including Slack Connect)](#slack-including-slack-connect) | manual for now | - | 1 | 4 | 6 |

### Marketing and web

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [Ad platforms: uploaded company lists (LinkedIn, Meta, Google, OpenAI) (parked)](#ad-platforms-uploaded-company-lists-linkedin-meta-google-openai-parked) | partly automatable | - | 1 | 2 | 8 |
| [LinkedIn Ads reporting](#linkedin-ads-reporting) | manual for now | - | 9 | 0 | 2 |
| [Website forms (www.facets.cloud)](#website-forms-wwwfacetscloud) | manual for now | - | 4 | 1 | 6 |
| [Website tags (Google Tag Manager)](#website-tags-google-tag-manager) | manual for now | - | 5 | 2 | 4 |

### People and manual stores

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [Laptops and local exports](#laptops-and-local-exports) | manual for now | - | 0 | 0 | 11 |
| [Google Drive, Sheets and shared drives](#google-drive-sheets-and-shared-drives) | manual for now | - | 0 | 1 | 10 |
| [Mailboxes (dpo@, sales, support)](#mailboxes-dpo-sales-support) | manual for now | - | 1 | 3 | 7 |
| [Support tickets and customer analysis exports](#support-tickets-and-customer-analysis-exports) | manual for now | - | 0 | 2 | 9 |

### Erasure Desk itself

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [Erasure Desk database](#erasure-desk-database) | automatable | - | 10 | 0 | 1 |

### Not yet audited (repo triage)

| Store | Deletion | Connector | ✔ | ~ | ? |
| --- | --- | --- | --: | --: | --: |
| [Control-plane and saas-cp-go (product backend)](#control-plane-and-saas-cp-go-product-backend) | manual for now | - | 0 | 4 | 7 |
| [tenants-service, tenant-mgmt-service, tenants-ui, billing-dashboard, cp-licenses](#tenants-service-tenant-mgmt-service-tenants-ui-billing-dashboard-cp-licenses) | manual for now | - | 0 | 4 | 7 |
| [skoop, crm, prospecting, aicrm-schema](#skoop-crm-prospecting-aicrm-schema) | manual for now | - | 0 | 4 | 7 |
| [flow-workspace, facets-bot, aiservice, giantwheel, facets-pmo-plugin](#flow-workspace-facets-bot-aiservice-giantwheel-facets-pmo-plugin) | manual for now | - | 0 | 4 | 7 |

## Open decisions

1. Smartlead block list: it needs the plain email, but we want to keep only a hash. Keep a plain email there or accept possible re-contact?
2. Praxis command and tool logs have a 90-day TTL but logs need 1 year. Raise it, or confirm these are not processing logs?
3. Which ClickUp spaces hold prospect or customer data?
4. Phone numbers in HubSpot: the user says Apollo and Exa, but outrider's code says Apollo does not reveal personal phones. Which feature supplies them?
5. Apollo contract: the user says it lets Facets act on Apollo's deletions and opt-outs. How do we receive those deletions?
6. Website consent: visitor tags (LinkedIn, AdRoll, RB2B, Hotjar, HubSpot) fire for Indian visitors before any choice. Switch India to default-deny?
7. Website form leads also go to Slack (#signups, #leads) with name and email. Clean those on erasure, or stop sending the email?
8. Is Techyon's users' data handled on their instruction only (Facets as processor)?
9. Who holds laptops exports and Drive sheets with contact lists, and is there device management?
10. Smartlead unsubscribe does not reach HubSpot today. Close that gap before deletion work?
11. Hosting region for Erasure Desk and the held-records vault (Mumbai suggested)?

## Store by store

### HubSpot CRM

| | |
| --- | --- |
| **System and owner** | ✔ outrider (the only code that writes it); tenant-mgmt holds a token too. Owner of the HubSpot account:<br>? unknown |
| **Personal data and fields** | ✔ Contact: name, job title, LinkedIn URL, city, state, country, work email. Profiling props: buying role, decision maker, seniority, side (US/IN), role basis and confidence. Notes with prospect reply text, tasks, calls.<br>~ Phone numbers |
| **Whose data** | ✔ Prospects (B2B contacts).<br>? Product signups (what tenant-mgmt sends is not in the repo) |
| **Where the data comes from** | ✔ Apollo API (name, title, work email, LinkedIn, location). User states phones come from Apollo and Exa, but<br>? outrider code says Apollo personal phones are not revealed: confirm |
| **Where it goes next** | ✔ Smartlead (email, name, company, up to 200 custom fields), Slack #outrider, Anthropic (reply bodies) |
| **Legal basis or consent** | ✔ No notice or consent record in code; basis for counsel (DPDP s.5, s.6, s.7).<br>✔ hs_marketable_status=false limits HubSpot marketing email only |
| **Retention (schedule v3)** | ✔ personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)). Held contact is tagged and opted out of email |
| **How to delete** | ✔ Contacts: HubSpot permanent GDPR delete. Calls and notes: archived (recoverable in the recycling bin for a while). Automatable: connector built and run against a HubSpot developer test account (2026-12-21), never against the real Facets account |
| **Copies: backups, replicas, logs** | ✔ Smartlead, outrider Mongo (hubspot_notes, contacts), Slack alerts.<br>? HubSpot's own backups and recycling-bin period |
| **Region** | ✔ US (stated by Harsh). Cross-border transfer: disclosure and contract item under DPDP s.16 |
| **Who and what can access it** | ✔ Private-app tokens held by outrider and tenant-mgmt.<br>? HubSpot users, roles and workflows (set in the UI) |
| **Still to find out** | Does a Smartlead unsubscribe ever reach HubSpot? (the code shows it does not; a human task asks). Which HubSpot lists, workflows, forms and CSV imports exist? Phone source conflict above. |

### Smartlead (parked)

| | |
| --- | --- |
| **System and owner** | ✔ outrider. Account owner:<br>? unknown |
| **Personal data and fields** | ✔ Lead: email, first and last name, company, website, up to 200 custom fields of play text. Sent and received email bodies |
| **Whose data** | ✔ Prospects |
| **Where the data comes from** | ✔ Pushed from HubSpot contacts by outrider plays |
| **Where it goes next** | ? Smartlead's own sub-processors (email sending) |
| **Legal basis or consent** | ✔ No notice or consent record in code; basis for counsel (DPDP s.5, s.6, s.7).<br>✔ Cold email still goes out even though HubSpot marketing is off |
| **Retention (schedule v3)** | ✔ personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)) |
| **How to delete** | ~ Lead and message delete by API. Block list needs the plain email (conflicts with hash-only suppression: decision open). Mock connector only |
| **Copies: backups, replicas, logs** | ? Smartlead backups; email already delivered to recipients' mailboxes cannot be recalled |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API key in outrider.<br>? Users and roles |
| **Still to find out** | Block list needs the plain email: keep one plain email there, or accept possible re-contact? Does a hard delete remove sent-mail copies? |

### Outrider Mongo

| | |
| --- | --- |
| **System and owner** | ✔ outrider |
| **Personal data and fields** | ✔ Collections: contacts, apollo_people, play_events, hubspot_notes, rb2b_visits and others.<br>~ Prospect profile, role inferences, reply text, visit records |
| **Whose data** | ✔ Prospects and identified website visitors |
| **Where the data comes from** | ✔ Apollo, HubSpot, RB2B dashboard, Exa research |
| **Where it goes next** | ~ Feeds HubSpot and Smartlead plays |
| **Legal basis or consent** | ✔ No notice or consent record in code; basis for counsel (DPDP s.5, s.6, s.7) |
| **Retention (schedule v3)** | ✔ personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)) |
| **How to delete** | ~ Delete by contact_key or email across collections. Connector not built (next one to build) |
| **Copies: backups, replicas, logs** | ? Mongo backups or snapshots for outrider |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Mongo users and network access not reviewed |
| **Still to find out** | Which Mongo instance and region? Backup schedule? Full field list per collection. |

### Outrider GCS bucket (runs, snapshots)

| | |
| --- | --- |
| **System and owner** | ✔ outrider |
| **Personal data and fields** | ~ Run outputs containing contact rows |
| **Whose data** | ~ Prospects |
| **Where the data comes from** | ✔ Generated by outrider runs |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ✔ No notice or consent record in code; basis for counsel (DPDP s.5, s.6, s.7) |
| **Retention (schedule v3)** | ~ personal_data: expire on a rolling schedule |
| **How to delete** | ? Delete objects and old versions; versioning not checked |
| **Copies: backups, replicas, logs** | ? Object versions |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Bucket policy not reviewed |
| **Still to find out** | Is versioning on? What rows do snapshots hold? |

### Apollo (source)

| | |
| --- | --- |
| **System and owner** | ~ vendor. Facets contact:<br>? unknown |
| **Personal data and fields** | ✔ Name, title, work email, LinkedIn, location, role start date |
| **Whose data** | ✔ Prospects |
| **Where the data comes from** | ~ vendor's own database |
| **Where it goes next** | ✔ Outrider reads it into HubSpot and Mongo |
| **Legal basis or consent** | ? Apollo's own basis; Facets has none recorded |
| **Retention (schedule v3)** | ✔ Vendor contract. Apollo keeps its own copy |
| **How to delete** | ✔ Vendor request. User states the contract lets Facets act on Apollo's deletions and opt-outs, so an Apollo-side deletion is an automatic trigger for our flow |
| **Copies: backups, replicas, logs** | ✔ Copies in outrider Mongo (apollo_people) and HubSpot |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API key in outrider |
| **Still to find out** | How do we learn about Apollo-side deletions (webhook, export, manual)? Contract clause wording. |

### Exa

| | |
| --- | --- |
| **System and owner** | ~ vendor |
| **Personal data and fields** | ✔ Web search and page reads to map names to domains.<br>~ Public page text about people |
| **Whose data** | ~ Prospects; people named on public pages |
| **Where the data comes from** | ✔ Public web pages |
| **Where it goes next** | ✔ Results feed company research and the role-basis evidence in HubSpot |
| **Legal basis or consent** | ? Not recorded |
| **Retention (schedule v3)** | ? Exa's retention of our queries unknown |
| **How to delete** | ? Vendor request |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API key in outrider |
| **Still to find out** | Does Exa keep query logs? User says phone numbers come partly from Exa: from which feature? |

### RB2B

| | |
| --- | --- |
| **System and owner** | ~ vendor; outrider scrapes its dashboard through a logged-in browser (bx CLI) |
| **Personal data and fields** | ✔ Company, location, last seen, referrer, pages of identified website visitors (masked on the free plan) |
| **Whose data** | ✔ Identified website visitors who never gave Facets their details |
| **Where the data comes from** | ✔ RB2B pixel on facets sites |
| **Where it goes next** | ✔ Stored in outrider Mongo (rb2b_visits) |
| **Legal basis or consent** | ✔ None. The code itself says consent sign-off is still open |
| **Retention (schedule v3)** | ✔ personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)) |
| **How to delete** | ? Vendor request plus delete rb2b_visits rows |
| **Copies: backups, replicas, logs** | ✔ outrider Mongo |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ A logged-in browser session used by the bx CLI |
| **Still to find out** | Consent sign-off. The pixel runs on www.facets.cloud through GTM, on by default for Indian visitors (see Website tags). Other sites? Does RB2B honour deletion requests? |

### Snitcher and TheirStack

| | |
| --- | --- |
| **System and owner** | ~ vendors |
| **Personal data and fields** | ✔ Company level: web-visit stats, job postings |
| **Whose data** | ✔ Companies, not people |
| **Where the data comes from** | ✔ APIs |
| **Where it goes next** | ✔ HubSpot company records |
| **Legal basis or consent** | ✔ n/a company data |
| **Retention (schedule v3)** | ✔ n/a unless a person is identified |
| **How to delete** | ✔ n/a |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API keys in outrider |
| **Still to find out** | Confirm no person-level fields ever arrive. |

### ClickUp

| | |
| --- | --- |
| **System and owner** | ? Not in any repo; owner unknown |
| **Personal data and fields** | ? Tasks, comments, assignees, free text. Which spaces hold prospect or customer data is unknown |
| **Whose data** | ? Staff, possibly prospects and customers |
| **Where the data comes from** | ? Manual entry |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Staff task history is a business record; contact mentions follow personal_data |
| **How to delete** | ~ Redact mentions, delete own comments. Mock connector only |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Which ClickUp spaces hold prospect or customer data? |

### Praxis chats, memories, files, feedback, accounts

| | |
| --- | --- |
| **System and owner** | ✔ agent-factory. Lives in the shared saas-cp Mongo (aiagents database) |
| **Personal data and fields** | ✔ Collections: sessions (full transcripts), agent_memories, artifacts (metadata plus GridFS file content), session_feedback, users, organization_memberships. Fields searched: user_info.email, user_id, user_email |
| **Whose data** | ✔ Product users and customers' staff; Facets staff |
| **Where the data comes from** | ✔ Typed by users, generated by agents |
| **Where it goes next** | ✔ Anthropic, OpenAI and Bedrock (prompts), Slack bot |
| **Legal basis or consent** | ? Terms and privacy notice not reviewed |
| **Retention (schedule v3)** | ✔ erase_now: deleted at once on an erasure request, no copy.<br>? Departs from Rule 8(3), confirm with counsel |
| **How to delete** | ✔ Works on mock and local test Mongo. Real mode blocked unless ERASURE_DESK_ALLOW_REAL_ERASE=1. Org-wide memories stay (not tied to one person) |
| **Copies: backups, replicas, logs** | ✔ Mongo daily snapshots (about 30 days), LLM vendor logs:<br>? retention unknown |
| **Region** | ✔ us-east-2 (saas-cp hard-codes it) |
| **Who and what can access it** | ✔ Same Mongo connection string for every service; auth being turned on (see saas-cp Mongo row) |
| **Still to find out** | Real-mode leftover scan not built. Are LLM keys on zero retention? Which agents share memory across users? |

### Praxis gateway audit (cli_gateway_audit)

| | |
| --- | --- |
| **System and owner** | ✔ agent-factory |
| **Personal data and fields** | ✔ user_email, tool called, arguments.<br>~ Arguments may contain personal data |
| **Whose data** | ✔ Product users |
| **Where the data comes from** | ✔ Written by the gateway on each tool call |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ✔ Security and processing log |
| **Retention (schedule v3)** | ✔ processing_log: 1 year from the row's own date (Rules 6(1)(e), 8(3)); identity replaced by a keyed hash on hold |
| **How to delete** | ✔ Hold, pseudonymise, delete when the year ends (built, mock and local test Mongo) |
| **Copies: backups, replicas, logs** | ✔ Mongo snapshots |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Shared Mongo |
| **Still to find out** | What do the stored arguments contain? Is a 1-year minimum already met? |

### Praxis command and tool logs

| | |
| --- | --- |
| **System and owner** | ✔ agent-factory |
| **Personal data and fields** | ✔ raptor_command_log and tool_executions (no person field, so not searchable by person) |
| **Whose data** | ~ Product users |
| **Where the data comes from** | ✔ Written at execution |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ✔ Processing log |
| **Retention (schedule v3)** | ✔ processing_log needs 1 year, but the code sets a 90-day TTL (below the minimum) |
| **How to delete** | ✔ TTL index drops rows; no per-person delete |
| **Copies: backups, replicas, logs** | ✔ Snapshots |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Shared Mongo |
| **Still to find out** | Raise the TTL to 1 year, or confirm these are not processing logs. |

### saas-cp Mongo (tenant control-plane DBs)

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp team. Mongo at mongo/control-plane, 3 replicas, 50G |
| **Personal data and fields** | ✔ One database per tenant, plus billing-service, tenant-mgmt, cross-control-plane, aiagents.<br>~ User accounts, tenant settings, activity |
| **Whose data** | ✔ Customers' users and Facets staff |
| **Where the data comes from** | ✔ Product use and signup |
| **Where it goes next** | ✔ Every service; AI agent holds URLs of all tenant control planes |
| **Legal basis or consent** | ? Customer contracts and privacy notice not reviewed |
| **Retention (schedule v3)** | ✔ personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)) (tenant DB is not dropped today) |
| **How to delete** | ✔ No tenant hard-delete exists: the DB is never dropped, soft_deleted is only a flag. Needs building |
| **Copies: backups, replicas, logs** | ✔ Daily snapshots (see row below) |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Auth: enforced in saas-dev since 2026-12-17, enforced in production from 2026-12-21 (change under way). Each service will get its own user later. Connectors must use their own read-only and delete users, never root |
| **Still to find out** | Per-service users: when? Tenant hard-delete design. |

### billing-service and tenant-mgmt Mongo

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp |
| **Personal data and fields** | ✔ billing_metadata, stripe_cust_id.<br>~ Signup record, contact email |
| **Whose data** | ✔ Customer contacts and signups |
| **Where the data comes from** | ✔ Signup and Stripe |
| **Where it goes next** | ✔ Stripe, HubSpot, AWS SES (tenant-mgmt) |
| **Legal basis or consent** | ? Contract for billing; signup basis unknown |
| **Retention (schedule v3)** | ✔ billing: at least 8 financial years (Companies Act s.128(5)); this overrides erasure. Other signup data: personal_data |
| **How to delete** | ? Keep invoice fields, delete the rest |
| **Copies: backups, replicas, logs** | ✔ Snapshots |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Same Mongo; runs with the dev Spring profile in production |
| **Still to find out** | What does tenant-mgmt send to HubSpot and SES at signup? Its source is not in the repo. |

### Tenant registry (customers)

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp template_input_type |
| **Personal data and fields** | ✔ name, billing_metadata, stripe_cust_id, soft_deleted |
| **Whose data** | ✔ Customer companies and billing contacts |
| **Where the data comes from** | ✔ Created at onboarding |
| **Where it goes next** | ✔ Stripe |
| **Legal basis or consent** | ~ Contract with the customer |
| **Retention (schedule v3)** | ✔ billing: 8 financial years |
| **How to delete** | ✔ Soft delete flag only |
| **Copies: backups, replicas, logs** | ✔ In git as config |
| **Region** | ✔ A code repository, not a hosted data region |
| **Who and what can access it** | ✔ Repo access |
| **Still to find out** | Does it hold personal names? |

### Mongo daily snapshots

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp |
| **Personal data and fields** | ✔ Full copy of all Mongo data (every database above) |
| **Whose data** | ✔ Everyone in those databases |
| **Where the data comes from** | ✔ Scheduled snapshot |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ✔ Backup |
| **Retention (schedule v3)** | ✔ About 30 days (730h), 40 copies. Not editable, so erased data ages out |
| **How to delete** | ✔ Do not edit. Log each erasure and replay it after any restore |
| **Copies: backups, replicas, logs** | ✔ n/a it is the copy |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ? Snapshot access not reviewed |
| **Still to find out** | Who can restore? Is the erasure log replayed after a restore (needs a procedure)? |

### S3 customer-artifacts (versioned)

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp |
| **Personal data and fields** | ✔ Customer files, every old version.<br>~ Anything the customer uploads |
| **Whose data** | ~ Customers' own users |
| **Where the data comes from** | ✔ Customer uploads |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ~ Processor: customer contract |
| **Retention (schedule v3)** | ✔ Per customer contract and instructions. Facets is the processor |
| **How to delete** | ✔ No lifecycle rule, so deleted objects stay as old versions: needs one |
| **Copies: backups, replicas, logs** | ✔ Noncurrent versions |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Per-tenant release roles have read-write on the whole bucket, no tenant prefix |
| **Still to find out** | Tenant prefix layout. Contract terms. |

### S3 Terraform state, artifact, deployment-context

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp |
| **Personal data and fields** | ~ Customer infra state: endpoints, secrets, emails |
| **Whose data** | ~ Customer staff |
| **Where the data comes from** | ✔ Terraform runs |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ~ Processor: customer contract |
| **Retention (schedule v3)** | ~ Follows the environment it describes |
| **How to delete** | ✔ Never edit state by hand; delete with the environment |
| **Copies: backups, replicas, logs** | ~ Versions |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Broad read-write for tenant release roles |
| **Still to find out** | Which state files contain personal data? |

### AWS Secrets Manager (per tenant)

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp |
| **Personal data and fields** | ~ Per-tenant secrets, some user tokens |
| **Whose data** | ~ Customer staff |
| **Where the data comes from** | ✔ Tenant configuration |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ~ Processor |
| **Retention (schedule v3)** | ~ Revoke at once on offboarding, then delete |
| **How to delete** | ? Delete secrets by tenant name |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ✔ Each tenant control-plane pod can read all secrets in the account (SecretsManagerReadWrite) |
| **Still to find out** | Scope the IAM policy (P1 fix). |

### Loki logs and Tempo traces

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp |
| **Personal data and fields** | ~ Emails, IPs, user ids and request data in log lines and spans |
| **Whose data** | ~ Product users |
| **Where the data comes from** | ✔ Application logs |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ✔ Processing log |
| **Retention (schedule v3)** | ✔ processing_log: 1 year minimum (Rule 8(3)). No retention is configured today |
| **How to delete** | ~ Loki per-line delete is hard; rely on retention. Deletion must be enabled |
| **Copies: backups, replicas, logs** | ✔ Logs on S3 (Loki) |
| **Region** | ✔ us-east-2 |
| **Who and what can access it** | ? Grafana access not reviewed |
| **Still to find out** | Set retention to at least 1 year and decide how a person's lines are handled. |

### saas-cp config in git (employee emails)

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp repo |
| **Personal data and fields** | ✔ ADMIN_USER_LIST: 12 named @facets.cloud addresses committed to git |
| **Whose data** | ✔ Facets employees |
| **Where the data comes from** | ✔ Added by engineers |
| **Where it goes next** | ✔ Every clone of the repo |
| **Legal basis or consent** | ~ Employment |
| **Retention (schedule v3)** | ~ While employed |
| **How to delete** | ? Git history keeps old values |
| **Copies: backups, replicas, logs** | ✔ Every clone and git history |
| **Region** | ✔ GitHub |
| **Who and what can access it** | ✔ Repo members |
| **Still to find out** | Move to a secret or config store? |

### Anthropic, OpenAI, Bedrock

| | |
| --- | --- |
| **System and owner** | ~ processors |
| **Personal data and fields** | ✔ Prompts with chat text (Praxis) and reply bodies (outrider) |
| **Whose data** | ✔ Product users and prospects |
| **Where the data comes from** | ✔ Sent by agents and plays |
| **Where it goes next** | ? Vendor sub-processors |
| **Legal basis or consent** | ? Processor contract not seen (s.8(2)) |
| **Retention (schedule v3)** | ? Zero or short retention for our keys is not confirmed |
| **How to delete** | ? Vendor request if they keep copies |
| **Copies: backups, replicas, logs** | ? Vendor logs |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API keys |
| **Still to find out** | Are our keys on zero retention? Which provider holds what? |

### Stripe

| | |
| --- | --- |
| **System and owner** | ~ processor |
| **Personal data and fields** | ✔ Customer and invoice data (stripe_cust_id) |
| **Whose data** | ✔ Customer billing contacts |
| **Where the data comes from** | ✔ Billing service |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ~ Contract |
| **Retention (schedule v3)** | ✔ billing: 8 financial years |
| **How to delete** | ? Invoices stay; other fields by request |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API keys |
| **Still to find out** | Which personal fields does Stripe hold beyond invoices? |

### Hotjar

| | |
| --- | --- |
| **System and owner** | ~ processor |
| **Personal data and fields** | ✔ Session recordings (referenced in control-plane config).<br>~ May record screens with personal data |
| **Whose data** | ~ Product users |
| **Where the data comes from** | ✔ Script in the control-plane UI.<br>✔ Also on www.facets.cloud through GTM (gated on analytics_storage, granted by default outside EEA/UK/CH) |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? No consent gate found in the control-plane UI |
| **Retention (schedule v3)** | ? Hotjar retention setting unknown |
| **How to delete** | ? Hotjar delete-by-user API or request |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Add a consent gate? What does it record? |

### AWS SES and ses-consumer

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp; the ses-consumer repo (not audited) |
| **Personal data and fields** | ✔ Signup and notification email.<br>~ Recipient addresses and bounces |
| **Whose data** | ~ Customer users and prospects |
| **Where the data comes from** | ✔ tenant-mgmt signup flow |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ? Delete stored events and suppression entries |
| **Copies: backups, replicas, logs** | ? SES logs |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | What does ses-consumer store and where? |

### Google OAuth, GitHub, GitLab, Bitbucket apps, disposable-email check

| | |
| --- | --- |
| **System and owner** | ✔ saas-cp config references these |
| **Personal data and fields** | ✔ OAuth links, repo access tokens.<br>✔ Signup email sent to a disposable-email API |
| **Whose data** | ~ Customer users |
| **Where the data comes from** | ✔ Sign-in and repo connect |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ~ Revoke the OAuth links and request vendor deletion |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ Tokens in config |
| **Still to find out** | Is the disposable-email API a processor with a contract? |

### Slack (including Slack Connect)

| | |
| --- | --- |
| **System and owner** | ? Workspace admin |
| **Personal data and fields** | ~ Bot alerts naming people, files, customer messages in shared channels |
| **Whose data** | ~ Staff, prospects, customers |
| **Where the data comes from** | ✔ Outrider and Praxis bots, people |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ~ Workspace setting |
| **How to delete** | ~ Delete or redact messages via admin tools |
| **Copies: backups, replicas, logs** | ? Exports |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Workspace retention setting? Which channels carry personal data? |

### Ad platforms: uploaded company lists (LinkedIn, Meta, Google, OpenAI) (parked)

Closed for now (2026-12-21): ad platforms hold company-level lists only, no names, emails or phones. The desk opens no ad tasks on an erasure (ERASURE_DESK_AD_TASKS=1 turns them back on). Revisit if a contact-based list or person-level ad data is ever found.

| | |
| --- | --- |
| **System and owner** | ✔ Marketing (whoever runs the ads; described to harsh on 2026-12-21).<br>? Name and platform logins |
| **Personal data and fields** | ✔ Per the ad owner: no names, emails or phone numbers are held in the ad platforms. Only company-level audience lists, aggregate clicks and per-company impressions.<br>~ Personal data mostly none expected.<br>? Not confirmed by looking inside each account; the old dynamic list is unknown (see below) |
| **Whose data** | ✔ Companies (high and medium ICP-fit accounts, India and US).<br>~ No individual is identified; people are reached by department and seniority above manager |
| **Where the data comes from** | ✔ Static company lists exported from HubSpot (accounts picked from Outrider's ICP research) and uploaded once to each platform, never refreshed.<br>? An earlier campaign used a dynamic list synced to HubSpot: company-based or contact-based is unknown |
| **Where it goes next** | ✔ HubSpot export to LinkedIn, Meta, Google and OpenAI campaign managers. Nothing flows back except aggregate results |
| **Legal basis or consent** | ~ Company-level targeting, so probably no personal data processed.<br>? Whether any platform keeps its own cookies or pixel data on the people shown the ads (not covered in the conversation) |
| **Retention (schedule v3)** | ✔ LinkedIn campaign running about a month, still on. Meta also run. OpenAI shut after about 7 days, Google after about 10.<br>~ The uploaded lists are still on the Google, OpenAI and Meta accounts even though those campaigns are shut. personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)) applies only if a person is ever found on a list |
| **How to delete** | ✔ Closed for now: the Erasure Desk opens no ad tasks (ERASURE_DESK_AD_TASKS=1 brings back app/ad_audiences.py: on a person's erase, one light tracked task per platform: check whether the person's company is on an uploaded list and that no list holds names, emails or phones (record 'Company lists only'); if a contact-based list is found, remove the person (record 'Done'). The request cannot close while a task is open. The HubSpot source step covers any contact-based HubSpot list).<br>✔ There is no opt-out procedure today and nobody has asked for one.<br>~ Google Customer Match and Meta customer lists can remove one person; LinkedIn contact lists must be re-uploaded; Google website remarketing has no per-person delete (list duration, max 540 days).<br>? How OpenAI removes anything |
| **Copies: backups, replicas, logs** | ✔ HubSpot (the source companies) and the export file that was uploaded.<br>? Where the export file sits now (a laptop or shared drive?) |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Ad account owners unknown |
| **Still to find out** | Delete the uploaded lists from the shut campaigns (Google, OpenAI, Meta) now, and from LinkedIn when it ends? Was the old dynamic list company- or contact-based, and is it still on any platform? Where is the exported file? Pixels, RB2B and the website tags were not covered in that conversation (see Website tags). |

### LinkedIn Ads reporting

| | |
| --- | --- |
| **System and owner** | ✔ outrider (read-only API) |
| **Personal data and fields** | ✔ Company-level report data (MEMBER_COMPANY pivot) |
| **Whose data** | ✔ Companies |
| **Where the data comes from** | ✔ LinkedIn API |
| **Where it goes next** | ✔ Outrider analysis |
| **Legal basis or consent** | ✔ n/a |
| **Retention (schedule v3)** | ✔ n/a company data |
| **How to delete** | ✔ n/a |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ✔ API token |
| **Still to find out** | Confirm no person-level fields. |

### Website forms (www.facets.cloud)

| | |
| --- | --- |
| **System and owner** | ✔ facets-website-monorepo (Next.js on Vercel), audited read-only 2026-12-21.<br>? Business owner (marketing) unconfirmed |
| **Personal data and fields** | ✔ Sign-up: first and last name, work email, goal, plan. Contact: name, work email, message. Demo request, gated content, ebook (adds company), newsletter: work email plus UTM fields and page URL. Webinar: name, work email, company. AWS Marketplace registration. Partner portal: partner login email, and partners' prospect leads (name, email, company, notes). All HubSpot posts carry the hubspotutk cookie and page URL |
| **Whose data** | ✔ Visitors, leads, webinar registrants, partners, and prospects named by partners (who never used the site) |
| **Where the data comes from** | ✔ Forms on the site, posted to the site's own API (app/api/forms/submit and others) |
| **Where it goes next** | ✔ HubSpot Forms API (portal on EU1, one form id per form), Slack webhooks (#signups, #leads: name and email in the message), Zoom webinar registrants API, AWS SES (partner magic-link emails), AWS Marketplace provisioning webhook. HubSpot Meetings iframe on /demo books straight into HubSpot. Sign-up to tenant-mgmt is switched off. Server logs record the client IP per submission (Vercel logs) |
| **Legal basis or consent** | ✔ No consent record is sent to HubSpot (no legalConsentOptions). Ebook form has an 'I agree to receive communications' checkbox; some forms show a notice line only.<br>? Whether the checkbox state reaches HubSpot |
| **Retention (schedule v3)** | ~ personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3)). Slack messages and Vercel logs follow their own workspace and log retention |
| **How to delete** | ~ The HubSpot contact and form submission (erasure desk HubSpot connector covers contacts; form submissions need checking).<br>? Slack messages in #signups and #leads, Zoom registrants, Vercel logs: manual |
| **Copies: backups, replicas, logs** | ✔ HubSpot, Slack channels, Zoom, Vercel logs.<br>? Vercel log retention |
| **Region** | ✔ HubSpot EU1 data centre (js-eu1 script).<br>? Vercel, Slack, Zoom regions |
| **Who and what can access it** | ? Who can read #signups and #leads; who has Vercel log access |
| **Still to find out** | Delete HubSpot form submissions as well as contacts? Clean #signups/#leads Slack history? Zoom registrant deletion. Partner-submitted prospect leads have no notice to the prospect. |

### Website tags (Google Tag Manager)

| | |
| --- | --- |
| **System and owner** | ✔ One live GTM container on www.facets.cloud (read from the public container file 2026-12-21).<br>? Container owner |
| **Personal data and fields** | ✔ Cookie and device ids, page views, IP-based visitor identification |
| **Whose data** | ✔ Every website visitor |
| **Where the data comes from** | ✔ Tags in the container: GA4 (two properties), Google Ads tag and conversion, conversion linker, LinkedIn Insight Tag, AdRoll pixel, Hotjar, HubSpot tracking script, RB2B, Snitcher radar, plus three paused custom tags. Vercel Analytics in code (cookieless).<br>~ Meta Pixel only via AdRoll: no direct Meta Pixel tag in the container. Leadsy no longer in the published container |
| **Where it goes next** | ✔ Google, LinkedIn, AdRoll, Hotjar, HubSpot, RB2B, Snitcher |
| **Legal basis or consent** | ✔ Cookie banner with Accept and Reject wired to Google Consent Mode. Default is DENIED only for EEA, UK and Switzerland and GRANTED everywhere else, India included, so for Indian visitors every tag fires on first page view before any choice; Reject then turns them off. Tags gated: LinkedIn and AdRoll on ad_storage; Hotjar, HubSpot, RB2B, Snitcher on analytics_storage; Google tags by built-in consent. Banner shows on marketing pages only (not docs) |
| **Retention (schedule v3)** | ? Per vendor settings (GA4 retention, Hotjar, RB2B, LinkedIn 180 days for Insight data) |
| **How to delete** | ~ Per vendor: GA4 user deletion API, Hotjar delete-by-user, LinkedIn and AdRoll by request, RB2B by request. Hard to tie a visitor to a person without a cookie id |
| **Copies: backups, replicas, logs** | ✔ Each vendor |
| **Region** | ? Per vendor |
| **Who and what can access it** | ? GTM account users (two GTM accounts exist, one legacy) |
| **Still to find out** | Default-deny for India too (prior consent)? What are the three paused tags? Does AdRoll sync to Meta? GA4 and Hotjar retention settings. |

### Laptops and local exports

| | |
| --- | --- |
| **System and owner** | ? Each staff member |
| **Personal data and fields** | ? CSV or XLSX exports from HubSpot, Smartlead, Apollo; downloaded reports; local repo clones; Downloads folders |
| **Whose data** | ? Prospects, customers |
| **Where the data comes from** | ? Manual exports |
| **Where it goes next** | ? Email, chat, drives |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? No rule: exports should follow the source record |
| **How to delete** | ? Manual: ask owners to delete and confirm. Cannot be automated without device management |
| **Copies: backups, replicas, logs** | ? Cloud-synced folders, backups |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Device encryption and MDM unknown |
| **Still to find out** | Is there MDM? Who exports contact lists and where do they save them? |

### Google Drive, Sheets and shared drives

| | |
| --- | --- |
| **System and owner** | ? Workspace admin |
| **Personal data and fields** | ? Contact spreadsheets, decks naming customer contacts |
| **Whose data** | ? Prospects, customers, staff |
| **Where the data comes from** | ? Manual |
| **Where it goes next** | ? Shared links |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ~ Drive search by email, then delete or redact (a connector can be built with a read-only service account) |
| **Copies: backups, replicas, logs** | ? Drive trash, versions, Vault |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Sharing settings unknown |
| **Still to find out** | Which drives hold contacts? Any public links? |

### Mailboxes (dpo@, sales, support)

| | |
| --- | --- |
| **System and owner** | ? Workspace admin |
| **Personal data and fields** | ~ Emails to and from prospects, customers and data subjects |
| **Whose data** | ~ Everyone who emails us |
| **Where the data comes from** | ✔ Email |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ~ Search and delete by Gmail API with domain-wide delegation limited to specific scopes |
| **Copies: backups, replicas, logs** | ? Vault, backups |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Is dpo@facets.cloud a Workspace mailbox with API access, or a forwarding rule? |

### Support tickets and customer analysis exports

| | |
| --- | --- |
| **System and owner** | ? Support tool not identified |
| **Personal data and fields** | ~ Customer contact names and emails; ticket exports in repos like Customer-Tickets-Analysis |
| **Whose data** | ~ Customers |
| **Where the data comes from** | ? Unknown |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ? Redact or remove from active use on request |
| **Copies: backups, replicas, logs** | ? Exports |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Which support tool? Which repos hold exports? |

### Erasure Desk database

| | |
| --- | --- |
| **System and owner** | ✔ erasure-desk (this tool) |
| **Personal data and fields** | ✔ Requests (email, phone), audit log, held-record pointers, hashed suppression entries, vault requests |
| **Whose data** | ✔ People who made a request |
| **Where the data comes from** | ✔ DPO mailbox and dashboard |
| **Where it goes next** | ✔ None outside the tool |
| **Legal basis or consent** | ✔ Needed to prove compliance |
| **Retention (schedule v3)** | ✔ Audit and request records: at least 1 year (processing log). Suppression keeps hashes only |
| **How to delete** | ✔ Append-only audit; never edited |
| **Copies: backups, replicas, logs** | ✔ Own backups to be decided |
| **Region** | ? To be chosen (Mumbai suggested) |
| **Who and what can access it** | ✔ Role-separated: DPO approves deletions, a separate vault authority releases held records |
| **Still to find out** | Backups and hosting region. |

### Control-plane and saas-cp-go (product backend)

| | |
| --- | --- |
| **System and owner** | ~ Facets engineering (repo triage: High) |
| **Personal data and fields** | ~ User accounts, auth, audit logs, customer environment data |
| **Whose data** | ~ Customers' users |
| **Where the data comes from** | ~ Product use |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ? Unknown |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Audit the repo. |

### tenants-service, tenant-mgmt-service, tenants-ui, billing-dashboard, cp-licenses

| | |
| --- | --- |
| **System and owner** | ~ Repo triage: High |
| **Personal data and fields** | ~ Tenant and customer records, signup and login, billing and licences |
| **Whose data** | ~ Customers |
| **Where the data comes from** | ~ Signup |
| **Where it goes next** | ? Unknown |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Billing 8 years; rest unknown |
| **How to delete** | ? Unknown |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Audit; this is where tenant-mgmt's HubSpot calls would be. |

### skoop, crm, prospecting, aicrm-schema

| | |
| --- | --- |
| **System and owner** | ~ Repo triage: High |
| **Personal data and fields** | ~ Prospect contacts, CRM schema for the Sales-CRM agent |
| **Whose data** | ~ Prospects |
| **Where the data comes from** | ~ Outrider-related |
| **Where it goes next** | ? HubSpot |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ? Unknown |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Audit; pairs with the outrider HubSpot trace. |

### flow-workspace, facets-bot, aiservice, giantwheel, facets-pmo-plugin

| | |
| --- | --- |
| **System and owner** | ~ Repo triage: High and Medium |
| **Personal data and fields** | ~ Org users and activity (Clerk), YouTube chat viewer names, AI prompts, on-call and progress records |
| **Whose data** | ~ Staff, viewers, users |
| **Where the data comes from** | ~ Apps |
| **Where it goes next** | ? Clerk and others |
| **Legal basis or consent** | ? Unknown |
| **Retention (schedule v3)** | ? Unknown |
| **How to delete** | ? Unknown |
| **Copies: backups, replicas, logs** | ? Unknown |
| **Region** | ? Unknown |
| **Who and what can access it** | ? Unknown |
| **Still to find out** | Audit each; staff data may fall outside DPDP erasure (employment records). |
