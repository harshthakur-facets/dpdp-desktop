"""The data map: every place Facets may hold a person's data, and what we know about it.

Each cell is written "v|text", "i|text" or "u|text":
  v = verified from code or config we read (repo audits, saas-cp config, the user's own statement where noted)
  i = inferred (likely, from names, vendor behaviour or the triage list; not seen in code)
  u = unknown (needs an answer from an owner)
Edit this file as answers come in, and change the letter when a cell is confirmed.

Sources: saas-cp DPDP audit (2026-12-16), HubSpot data trace (2026-12-16), Facets-org repo triage (2026-12-17),
retention schedule v3 (2026-12-18), the saas-cp Mongo auth notice (2026-12-18), and decisions made in this project.
Technical summary, not legal advice.
"""

from __future__ import annotations

import re

# The cells shown for every store, in order: (key, label)
FIELDS = [
    ("owner", "System and owner"), ("categories", "Personal data and fields"), ("subjects", "Whose data"),
    ("source", "Where the data comes from"), ("flows", "Where it goes next"), ("basis", "Legal basis or consent"),
    ("retention", "Retention (schedule v3)"), ("deletion", "How to delete"), ("copies", "Copies: backups, replicas, logs"),
    ("region", "Region"), ("access", "Who and what can access it"), ("open", "Still to find out"),
]

GROUPS = ["Sales and outreach (outrider)", "Praxis (agent-factory)", "Product platform (saas-cp)", "Vendors and processors",
          "Marketing and web", "People and manual stores", "Erasure Desk itself", "Not yet audited (repo triage)"]

NO_BASIS = "v|No notice or consent record in code; basis for counsel (DPDP s.5, s.6, s.7)"
P1 = "personal_data: restricted copy until 1 year after last processing, then erase (Rule 8(3))"


def _s(name, group, auto, connector, **cells):
    return dict(name=name, group=group, auto=auto, connector=connector, cells=cells)


STORES_RAW = [
    # ---------------- Sales and outreach ----------------
    _s("HubSpot CRM", GROUPS[0], "yes", "hubspot",
       owner="v|outrider (the only code that writes it); tenant-mgmt holds a token too. Owner of the HubSpot account: u|unknown",
       categories="v|Contact: name, job title, LinkedIn URL, city, state, country, work email. Profiling props: buying role, decision maker, seniority, side (US/IN), role basis and confidence. Notes with prospect reply text, tasks, calls. i|Phone numbers",
       subjects="v|Prospects (B2B contacts). u|Product signups (what tenant-mgmt sends is not in the repo)",
       source="v|Apollo API (name, title, work email, LinkedIn, location). User states phones come from Apollo and Exa, but u|outrider code says Apollo personal phones are not revealed: confirm",
       flows="v|Smartlead (email, name, company, up to 200 custom fields), Slack #outrider, Anthropic (reply bodies)",
       basis=NO_BASIS + ". v|hs_marketable_status=false limits HubSpot marketing email only",
       retention="v|" + P1 + ". Held contact is tagged and opted out of email",
       deletion="v|Contacts: HubSpot permanent GDPR delete. Calls and notes: archived (recoverable in the recycling bin for a while). Automatable: connector built and run against a HubSpot developer test account (2026-12-21), never against the real Facets account",
       copies="v|Smartlead, outrider Mongo (hubspot_notes, contacts), Slack alerts. u|HubSpot's own backups and recycling-bin period",
       region="v|US (stated by Harsh). Cross-border transfer: disclosure and contract item under DPDP s.16",
       access="v|Private-app tokens held by outrider and tenant-mgmt. u|HubSpot users, roles and workflows (set in the UI)",
       open="Does a Smartlead unsubscribe ever reach HubSpot? (the code shows it does not; a human task asks). Which HubSpot lists, workflows, forms and CSV imports exist? Phone source conflict above."),
    _s("Smartlead", GROUPS[0], "partial", "smartlead",
       owner="v|outrider. Account owner: u|unknown",
       categories="v|Lead: email, first and last name, company, website, up to 200 custom fields of play text. Sent and received email bodies",
       subjects="v|Prospects", source="v|Pushed from HubSpot contacts by outrider plays",
       flows="u|Smartlead's own sub-processors (email sending)",
       basis=NO_BASIS + ". v|Cold email still goes out even though HubSpot marketing is off",
       retention="v|" + P1,
       deletion="i|Lead and message delete by API. Block list needs the plain email (conflicts with hash-only suppression: decision open). Mock connector only",
       copies="u|Smartlead backups; email already delivered to recipients' mailboxes cannot be recalled",
       region="u|Unknown", access="v|API key in outrider. u|Users and roles",
       open="Block list needs the plain email: keep one plain email there, or accept possible re-contact? Does a hard delete remove sent-mail copies?"),
    _s("Outrider Mongo", GROUPS[0], "no", None,
       owner="v|outrider",
       categories="v|Collections: contacts, apollo_people, play_events, hubspot_notes, rb2b_visits and others. i|Prospect profile, role inferences, reply text, visit records",
       subjects="v|Prospects and identified website visitors", source="v|Apollo, HubSpot, RB2B dashboard, Exa research",
       flows="i|Feeds HubSpot and Smartlead plays", basis=NO_BASIS,
       retention="v|" + P1, deletion="i|Delete by contact_key or email across collections. Connector not built (next one to build)",
       copies="u|Mongo backups or snapshots for outrider", region="u|Unknown",
       access="u|Mongo users and network access not reviewed", open="Which Mongo instance and region? Backup schedule? Full field list per collection."),
    _s("Outrider GCS bucket (runs, snapshots)", GROUPS[0], "no", None,
       owner="v|outrider", categories="i|Run outputs containing contact rows", subjects="i|Prospects",
       source="v|Generated by outrider runs", flows="u|Unknown", basis=NO_BASIS,
       retention="i|personal_data: expire on a rolling schedule", deletion="u|Delete objects and old versions; versioning not checked",
       copies="u|Object versions", region="u|Unknown", access="u|Bucket policy not reviewed", open="Is versioning on? What rows do snapshots hold?"),
    _s("Apollo (source)", GROUPS[0], "partial", None,
       owner="vendor. Facets contact: u|unknown", categories="v|Name, title, work email, LinkedIn, location, role start date",
       subjects="v|Prospects", source="vendor's own database", flows="v|Outrider reads it into HubSpot and Mongo",
       basis="u|Apollo's own basis; Facets has none recorded", retention="v|Vendor contract. Apollo keeps its own copy",
       deletion="v|Vendor request. User states the contract lets Facets act on Apollo's deletions and opt-outs, so an Apollo-side deletion is an automatic trigger for our flow",
       copies="v|Copies in outrider Mongo (apollo_people) and HubSpot", region="u|Unknown", access="v|API key in outrider",
       open="How do we learn about Apollo-side deletions (webhook, export, manual)? Contract clause wording."),
    _s("Exa", GROUPS[0], "no", None,
       owner="vendor", categories="v|Web search and page reads to map names to domains. i|Public page text about people",
       subjects="i|Prospects; people named on public pages", source="v|Public web pages",
       flows="v|Results feed company research and the role-basis evidence in HubSpot", basis="u|Not recorded",
       retention="u|Exa's retention of our queries unknown", deletion="u|Vendor request", copies="u|Unknown", region="u|Unknown",
       access="v|API key in outrider", open="Does Exa keep query logs? User says phone numbers come partly from Exa: from which feature?"),
    _s("RB2B", GROUPS[0], "no", None,
       owner="vendor; outrider scrapes its dashboard through a logged-in browser (bx CLI)",
       categories="v|Company, location, last seen, referrer, pages of identified website visitors (masked on the free plan)",
       subjects="v|Identified website visitors who never gave Facets their details", source="v|RB2B pixel on facets sites",
       flows="v|Stored in outrider Mongo (rb2b_visits)", basis="v|None. The code itself says consent sign-off is still open",
       retention="v|" + P1, deletion="u|Vendor request plus delete rb2b_visits rows", copies="v|outrider Mongo",
       region="u|Unknown", access="v|A logged-in browser session used by the bx CLI",
       open="Consent sign-off. The pixel runs on www.facets.cloud through GTM, on by default for Indian visitors (see Website tags). Other sites? Does RB2B honour deletion requests?"),
    _s("Snitcher and TheirStack", GROUPS[0], "no", None,
       owner="vendors", categories="v|Company level: web-visit stats, job postings", subjects="v|Companies, not people",
       source="v|APIs", flows="v|HubSpot company records", basis="n/a company data",
       retention="n/a unless a person is identified", deletion="n/a", copies="u|Unknown", region="u|Unknown", access="v|API keys in outrider",
       open="Confirm no person-level fields ever arrive."),
    _s("ClickUp", GROUPS[0], "partial", "clickup",
       owner="u|Not in any repo; owner unknown", categories="u|Tasks, comments, assignees, free text. Which spaces hold prospect or customer data is unknown",
       subjects="u|Staff, possibly prospects and customers", source="u|Manual entry", flows="u|Unknown", basis="u|Unknown",
       retention="u|Staff task history is a business record; contact mentions follow personal_data", deletion="i|Redact mentions, delete own comments. Mock connector only",
       copies="u|Unknown", region="u|Unknown", access="u|Unknown", open="Which ClickUp spaces hold prospect or customer data?"),
    # ---------------- Praxis ----------------
    _s("Praxis chats, memories, files, feedback, accounts", GROUPS[1], "yes", "praxis",
       owner="v|agent-factory. Lives in the shared saas-cp Mongo (aiagents database)",
       categories="v|Collections: sessions (full transcripts), agent_memories, artifacts (metadata plus GridFS file content), session_feedback, users, organization_memberships. Fields searched: user_info.email, user_id, user_email",
       subjects="v|Product users and customers' staff; Facets staff", source="v|Typed by users, generated by agents",
       flows="v|Anthropic, OpenAI and Bedrock (prompts), Slack bot", basis="u|Terms and privacy notice not reviewed",
       retention="v|erase_now: deleted at once on an erasure request, no copy. u|Departs from Rule 8(3), confirm with counsel", deletion="v|Works on mock and local test Mongo. Real mode blocked unless ERASURE_DESK_ALLOW_REAL_ERASE=1. Org-wide memories stay (not tied to one person)",
       copies="v|Mongo daily snapshots (about 30 days), LLM vendor logs: u|retention unknown", region="v|us-east-2 (saas-cp hard-codes it)",
       access="v|Same Mongo connection string for every service; auth being turned on (see saas-cp Mongo row)",
       open="Real-mode leftover scan not built. Are LLM keys on zero retention? Which agents share memory across users?"),
    _s("Praxis gateway audit (cli_gateway_audit)", GROUPS[1], "yes", "praxis",
       owner="v|agent-factory", categories="v|user_email, tool called, arguments. i|Arguments may contain personal data",
       subjects="v|Product users", source="v|Written by the gateway on each tool call", flows="u|Unknown",
       basis="v|Security and processing log", retention="v|processing_log: 1 year from the row's own date (Rules 6(1)(e), 8(3)); identity replaced by a keyed hash on hold",
       deletion="v|Hold, pseudonymise, delete when the year ends (built, mock and local test Mongo)", copies="v|Mongo snapshots", region="v|us-east-2",
       access="v|Shared Mongo", open="What do the stored arguments contain? Is a 1-year minimum already met?"),
    _s("Praxis command and tool logs", GROUPS[1], "no", None,
       owner="v|agent-factory", categories="v|raptor_command_log and tool_executions (no person field, so not searchable by person)",
       subjects="i|Product users", source="v|Written at execution", flows="u|Unknown", basis="v|Processing log",
       retention="v|processing_log needs 1 year, but the code sets a 90-day TTL (below the minimum)", deletion="v|TTL index drops rows; no per-person delete",
       copies="v|Snapshots", region="v|us-east-2", access="v|Shared Mongo", open="Raise the TTL to 1 year, or confirm these are not processing logs."),
    # ---------------- saas-cp ----------------
    _s("saas-cp Mongo (tenant control-plane DBs)", GROUPS[2], "no", None,
       owner="v|saas-cp team. Mongo at mongo/control-plane, 3 replicas, 50G",
       categories="v|One database per tenant, plus billing-service, tenant-mgmt, cross-control-plane, aiagents. i|User accounts, tenant settings, activity",
       subjects="v|Customers' users and Facets staff", source="v|Product use and signup", flows="v|Every service; AI agent holds URLs of all tenant control planes",
       basis="u|Customer contracts and privacy notice not reviewed", retention="v|" + P1 + " (tenant DB is not dropped today)",
       deletion="v|No tenant hard-delete exists: the DB is never dropped, soft_deleted is only a flag. Needs building",
       copies="v|Daily snapshots (see row below)", region="v|us-east-2",
       access="v|Auth: enforced in saas-dev since 2026-12-17, enforced in production from 2026-12-21 (change under way). Each service will get its own user later. Connectors must use their own read-only and delete users, never root",
       open="Per-service users: when? Tenant hard-delete design."),
    _s("billing-service and tenant-mgmt Mongo", GROUPS[2], "no", None,
       owner="v|saas-cp", categories="v|billing_metadata, stripe_cust_id. i|Signup record, contact email", subjects="v|Customer contacts and signups",
       source="v|Signup and Stripe", flows="v|Stripe, HubSpot, AWS SES (tenant-mgmt)", basis="u|Contract for billing; signup basis unknown",
       retention="v|billing: at least 8 financial years (Companies Act s.128(5)); this overrides erasure. Other signup data: personal_data", deletion="u|Keep invoice fields, delete the rest",
       copies="v|Snapshots", region="v|us-east-2", access="v|Same Mongo; runs with the dev Spring profile in production",
       open="What does tenant-mgmt send to HubSpot and SES at signup? Its source is not in the repo."),
    _s("Tenant registry (customers)", GROUPS[2], "no", None,
       owner="v|saas-cp template_input_type", categories="v|name, billing_metadata, stripe_cust_id, soft_deleted", subjects="v|Customer companies and billing contacts",
       source="v|Created at onboarding", flows="v|Stripe", basis="i|Contract with the customer", retention="v|billing: 8 financial years",
       deletion="v|Soft delete flag only", copies="v|In git as config", region="v|A code repository, not a hosted data region", access="v|Repo access", open="Does it hold personal names?"),
    _s("Mongo daily snapshots", GROUPS[2], "no", None,
       owner="v|saas-cp", categories="v|Full copy of all Mongo data (every database above)", subjects="v|Everyone in those databases", source="v|Scheduled snapshot",
       flows="u|Unknown", basis="v|Backup", retention="v|About 30 days (730h), 40 copies. Not editable, so erased data ages out",
       deletion="v|Do not edit. Log each erasure and replay it after any restore", copies="n/a it is the copy", region="v|us-east-2", access="u|Snapshot access not reviewed",
       open="Who can restore? Is the erasure log replayed after a restore (needs a procedure)?"),
    _s("S3 customer-artifacts (versioned)", GROUPS[2], "no", None,
       owner="v|saas-cp", categories="v|Customer files, every old version. i|Anything the customer uploads", subjects="i|Customers' own users",
       source="v|Customer uploads", flows="u|Unknown", basis="Processor: customer contract",
       retention="v|Per customer contract and instructions. Facets is the processor", deletion="v|No lifecycle rule, so deleted objects stay as old versions: needs one",
       copies="v|Noncurrent versions", region="v|us-east-2", access="v|Per-tenant release roles have read-write on the whole bucket, no tenant prefix", open="Tenant prefix layout. Contract terms."),
    _s("S3 Terraform state, artifact, deployment-context", GROUPS[2], "no", None,
       owner="v|saas-cp", categories="i|Customer infra state: endpoints, secrets, emails", subjects="i|Customer staff", source="v|Terraform runs",
       flows="u|Unknown", basis="Processor: customer contract", retention="i|Follows the environment it describes", deletion="v|Never edit state by hand; delete with the environment",
       copies="i|Versions", region="v|us-east-2", access="v|Broad read-write for tenant release roles", open="Which state files contain personal data?"),
    _s("AWS Secrets Manager (per tenant)", GROUPS[2], "no", None,
       owner="v|saas-cp", categories="i|Per-tenant secrets, some user tokens", subjects="i|Customer staff", source="v|Tenant configuration",
       flows="u|Unknown", basis="Processor", retention="i|Revoke at once on offboarding, then delete", deletion="u|Delete secrets by tenant name", copies="u|Unknown",
       region="v|us-east-2", access="v|Each tenant control-plane pod can read all secrets in the account (SecretsManagerReadWrite)", open="Scope the IAM policy (P1 fix)."),
    _s("Loki logs and Tempo traces", GROUPS[2], "no", None,
       owner="v|saas-cp", categories="i|Emails, IPs, user ids and request data in log lines and spans", subjects="i|Product users", source="v|Application logs",
       flows="u|Unknown", basis="v|Processing log", retention="v|processing_log: 1 year minimum (Rule 8(3)). No retention is configured today",
       deletion="i|Loki per-line delete is hard; rely on retention. Deletion must be enabled", copies="v|Logs on S3 (Loki)", region="v|us-east-2",
       access="u|Grafana access not reviewed", open="Set retention to at least 1 year and decide how a person's lines are handled."),
    _s("saas-cp config in git (employee emails)", GROUPS[2], "no", None,
       owner="v|saas-cp repo", categories="v|ADMIN_USER_LIST: 12 named @facets.cloud addresses committed to git", subjects="v|Facets employees",
       source="v|Added by engineers", flows="v|Every clone of the repo", basis="Employment", retention="i|While employed", deletion="u|Git history keeps old values",
       copies="v|Every clone and git history", region="v|GitHub", access="v|Repo members", open="Move to a secret or config store?"),
    # ---------------- Vendors and processors ----------------
    _s("Anthropic, OpenAI, Bedrock", GROUPS[3], "no", None,
       owner="processors", categories="v|Prompts with chat text (Praxis) and reply bodies (outrider)", subjects="v|Product users and prospects",
       source="v|Sent by agents and plays", flows="u|Vendor sub-processors", basis="u|Processor contract not seen (s.8(2))",
       retention="u|Zero or short retention for our keys is not confirmed", deletion="u|Vendor request if they keep copies", copies="u|Vendor logs",
       region="u|Unknown", access="v|API keys", open="Are our keys on zero retention? Which provider holds what?"),
    _s("Stripe", GROUPS[3], "no", None,
       owner="processor", categories="v|Customer and invoice data (stripe_cust_id)", subjects="v|Customer billing contacts", source="v|Billing service",
       flows="u|Unknown", basis="Contract", retention="v|billing: 8 financial years", deletion="u|Invoices stay; other fields by request", copies="u|Unknown",
       region="u|Unknown", access="v|API keys", open="Which personal fields does Stripe hold beyond invoices?"),
    _s("Hotjar", GROUPS[3], "no", None,
       owner="processor", categories="v|Session recordings (referenced in control-plane config). i|May record screens with personal data", subjects="i|Product users",
       source="v|Script in the control-plane UI. v|Also on www.facets.cloud through GTM (gated on analytics_storage, granted by default outside EEA/UK/CH)", flows="u|Unknown", basis="u|No consent gate found in the control-plane UI", retention="u|Hotjar retention setting unknown",
       deletion="u|Hotjar delete-by-user API or request", copies="u|Unknown", region="u|Unknown", access="u|Unknown", open="Add a consent gate? What does it record?"),
    _s("AWS SES and ses-consumer", GROUPS[3], "no", None,
       owner="v|saas-cp; the ses-consumer repo (not audited)", categories="v|Signup and notification email. i|Recipient addresses and bounces", subjects="i|Customer users and prospects",
       source="v|tenant-mgmt signup flow", flows="u|Unknown", basis="u|Unknown", retention="u|Unknown", deletion="u|Delete stored events and suppression entries",
       copies="u|SES logs", region="u|Unknown", access="u|Unknown", open="What does ses-consumer store and where?"),
    _s("Google OAuth, GitHub, GitLab, Bitbucket apps, disposable-email check", GROUPS[3], "no", None,
       owner="v|saas-cp config references these", categories="v|OAuth links, repo access tokens. v|Signup email sent to a disposable-email API", subjects="i|Customer users",
       source="v|Sign-in and repo connect", flows="u|Unknown", basis="u|Unknown", retention="u|Unknown", deletion="i|Revoke the OAuth links and request vendor deletion",
       copies="u|Unknown", region="u|Unknown", access="v|Tokens in config", open="Is the disposable-email API a processor with a contract?"),
    _s("Slack (including Slack Connect)", GROUPS[3], "no", None,
       owner="u|Workspace admin", categories="i|Bot alerts naming people, files, customer messages in shared channels", subjects="i|Staff, prospects, customers",
       source="v|Outrider and Praxis bots, people", flows="u|Unknown", basis="u|Unknown", retention="i|Workspace setting", deletion="i|Delete or redact messages via admin tools",
       copies="u|Exports", region="u|Unknown", access="u|Unknown", open="Workspace retention setting? Which channels carry personal data?"),
    # ---------------- Marketing and web ----------------
    _s("Ad platforms: uploaded company lists (LinkedIn, Meta, Google, OpenAI)", GROUPS[4], "partial", None,
       owner="v|Marketing (whoever runs the ads; described to harsh on 2026-12-21). u|Name and platform logins",
       categories="v|Per the ad owner: no names, emails or phone numbers are held in the ad platforms. Only company-level audience lists, aggregate clicks and per-company impressions. i|Personal data mostly none expected. u|Not confirmed by looking inside each account; the old dynamic list is unknown (see below)",
       subjects="v|Companies (high and medium ICP-fit accounts, India and US). i|No individual is identified; people are reached by department and seniority above manager",
       source="v|Static company lists exported from HubSpot (accounts picked from Outrider's ICP research) and uploaded once to each platform, never refreshed. u|An earlier campaign used a dynamic list synced to HubSpot: company-based or contact-based is unknown",
       flows="v|HubSpot export to LinkedIn, Meta, Google and OpenAI campaign managers. Nothing flows back except aggregate results",
       basis="i|Company-level targeting, so probably no personal data processed. u|Whether any platform keeps its own cookies or pixel data on the people shown the ads (not covered in the conversation)",
       retention="v|LinkedIn campaign running about a month, still on. Meta also run. OpenAI shut after about 7 days, Google after about 10. i|The uploaded lists are still on the Google, OpenAI and Meta accounts even though those campaigns are shut. " + P1 + " applies only if a person is ever found on a list",
       deletion="v|Closed for now: the Erasure Desk opens no ad tasks (ERASURE_DESK_AD_TASKS=1 brings back app/ad_audiences.py: on a person's erase, one light tracked task per platform: check whether the person's company is on an uploaded list and that no list holds names, emails or phones (record 'Company lists only'); if a contact-based list is found, remove the person (record 'Done'). The request cannot close while a task is open. The HubSpot source step covers any contact-based HubSpot list). v|There is no opt-out procedure today and nobody has asked for one. i|Google Customer Match and Meta customer lists can remove one person; LinkedIn contact lists must be re-uploaded; Google website remarketing has no per-person delete (list duration, max 540 days). u|How OpenAI removes anything",
       copies="v|HubSpot (the source companies) and the export file that was uploaded. u|Where the export file sits now (a laptop or shared drive?)",
       region="u|Unknown", access="u|Ad account owners unknown",
       open="Delete the uploaded lists from the shut campaigns (Google, OpenAI, Meta) now, and from LinkedIn when it ends? Was the old dynamic list company- or contact-based, and is it still on any platform? Where is the exported file? Pixels, RB2B and the website tags were not covered in that conversation (see Website tags)."),
    _s("LinkedIn Ads reporting", GROUPS[4], "no", None,
       owner="v|outrider (read-only API)", categories="v|Company-level report data (MEMBER_COMPANY pivot)", subjects="v|Companies",
       source="v|LinkedIn API", flows="v|Outrider analysis", basis="n/a", retention="n/a company data", deletion="n/a", copies="u|Unknown", region="u|Unknown",
       access="v|API token", open="Confirm no person-level fields."),
    _s("Website forms (www.facets.cloud)", GROUPS[4], "no", None,
       owner="v|facets-website-monorepo (Next.js on Vercel), audited read-only 2026-12-21. u|Business owner (marketing) unconfirmed",
       categories="v|Sign-up: first and last name, work email, goal, plan. Contact: name, work email, message. Demo request, gated content, ebook (adds company), newsletter: work email plus UTM fields and page URL. Webinar: name, work email, company. AWS Marketplace registration. Partner portal: partner login email, and partners' prospect leads (name, email, company, notes). All HubSpot posts carry the hubspotutk cookie and page URL",
       subjects="v|Visitors, leads, webinar registrants, partners, and prospects named by partners (who never used the site)",
       source="v|Forms on the site, posted to the site's own API (app/api/forms/submit and others)",
       flows="v|HubSpot Forms API (portal on EU1, one form id per form), Slack webhooks (#signups, #leads: name and email in the message), Zoom webinar registrants API, AWS SES (partner magic-link emails), AWS Marketplace provisioning webhook. HubSpot Meetings iframe on /demo books straight into HubSpot. Sign-up to tenant-mgmt is switched off. Server logs record the client IP per submission (Vercel logs)",
       basis="v|No consent record is sent to HubSpot (no legalConsentOptions). Ebook form has an 'I agree to receive communications' checkbox; some forms show a notice line only. u|Whether the checkbox state reaches HubSpot",
       retention="i|" + P1 + ". Slack messages and Vercel logs follow their own workspace and log retention",
       deletion="i|The HubSpot contact and form submission (erasure desk HubSpot connector covers contacts; form submissions need checking). u|Slack messages in #signups and #leads, Zoom registrants, Vercel logs: manual",
       copies="v|HubSpot, Slack channels, Zoom, Vercel logs. u|Vercel log retention",
       region="v|HubSpot EU1 data centre (js-eu1 script). u|Vercel, Slack, Zoom regions",
       access="u|Who can read #signups and #leads; who has Vercel log access",
       open="Delete HubSpot form submissions as well as contacts? Clean #signups/#leads Slack history? Zoom registrant deletion. Partner-submitted prospect leads have no notice to the prospect."),
    _s("Website tags (Google Tag Manager)", GROUPS[4], "no", None,
       owner="v|One live GTM container on www.facets.cloud (read from the public container file 2026-12-21). u|Container owner",
       categories="v|Cookie and device ids, page views, IP-based visitor identification",
       subjects="v|Every website visitor",
       source="v|Tags in the container: GA4 (two properties), Google Ads tag and conversion, conversion linker, LinkedIn Insight Tag, AdRoll pixel, Hotjar, HubSpot tracking script, RB2B, Snitcher radar, plus three paused custom tags. Vercel Analytics in code (cookieless). i|Meta Pixel only via AdRoll: no direct Meta Pixel tag in the container. Leadsy no longer in the published container",
       flows="v|Google, LinkedIn, AdRoll, Hotjar, HubSpot, RB2B, Snitcher",
       basis="v|Cookie banner with Accept and Reject wired to Google Consent Mode. Default is DENIED only for EEA, UK and Switzerland and GRANTED everywhere else, India included, so for Indian visitors every tag fires on first page view before any choice; Reject then turns them off. Tags gated: LinkedIn and AdRoll on ad_storage; Hotjar, HubSpot, RB2B, Snitcher on analytics_storage; Google tags by built-in consent. Banner shows on marketing pages only (not docs)",
       retention="u|Per vendor settings (GA4 retention, Hotjar, RB2B, LinkedIn 180 days for Insight data)",
       deletion="i|Per vendor: GA4 user deletion API, Hotjar delete-by-user, LinkedIn and AdRoll by request, RB2B by request. Hard to tie a visitor to a person without a cookie id",
       copies="v|Each vendor", region="u|Per vendor", access="u|GTM account users (two GTM accounts exist, one legacy)",
       open="Default-deny for India too (prior consent)? What are the three paused tags? Does AdRoll sync to Meta? GA4 and Hotjar retention settings."),
    # ---------------- People and manual stores ----------------
    _s("Laptops and local exports", GROUPS[5], "no", None,
       owner="u|Each staff member", categories="u|CSV or XLSX exports from HubSpot, Smartlead, Apollo; downloaded reports; local repo clones; Downloads folders",
       subjects="u|Prospects, customers", source="u|Manual exports", flows="u|Email, chat, drives", basis="u|Unknown", retention="u|No rule: exports should follow the source record",
       deletion="u|Manual: ask owners to delete and confirm. Cannot be automated without device management", copies="u|Cloud-synced folders, backups", region="u|Unknown",
       access="u|Device encryption and MDM unknown", open="Is there MDM? Who exports contact lists and where do they save them?"),
    _s("Google Drive, Sheets and shared drives", GROUPS[5], "no", None,
       owner="u|Workspace admin", categories="u|Contact spreadsheets, decks naming customer contacts", subjects="u|Prospects, customers, staff", source="u|Manual",
       flows="u|Shared links", basis="u|Unknown", retention="u|Unknown", deletion="i|Drive search by email, then delete or redact (a connector can be built with a read-only service account)",
       copies="u|Drive trash, versions, Vault", region="u|Unknown", access="u|Sharing settings unknown", open="Which drives hold contacts? Any public links?"),
    _s("Mailboxes (dpo@, sales, support)", GROUPS[5], "no", None,
       owner="u|Workspace admin", categories="i|Emails to and from prospects, customers and data subjects", subjects="i|Everyone who emails us", source="v|Email",
       flows="u|Unknown", basis="u|Unknown", retention="u|Unknown", deletion="i|Search and delete by Gmail API with domain-wide delegation limited to specific scopes",
       copies="u|Vault, backups", region="u|Unknown", access="u|Unknown", open="Is dpo@facets.cloud a Workspace mailbox with API access, or a forwarding rule?"),
    _s("Support tickets and customer analysis exports", GROUPS[5], "no", None,
       owner="u|Support tool not identified", categories="i|Customer contact names and emails; ticket exports in repos like Customer-Tickets-Analysis", subjects="i|Customers",
       source="u|Unknown", flows="u|Unknown", basis="u|Unknown", retention="u|Unknown", deletion="u|Redact or remove from active use on request", copies="u|Exports",
       region="u|Unknown", access="u|Unknown", open="Which support tool? Which repos hold exports?"),
    # ---------------- Erasure Desk ----------------
    _s("Erasure Desk database", GROUPS[6], "yes", None,
       owner="v|erasure-desk (this tool)", categories="v|Requests (email, phone), audit log, held-record pointers, hashed suppression entries, vault requests",
       subjects="v|People who made a request", source="v|DPO mailbox and dashboard", flows="v|None outside the tool", basis="v|Needed to prove compliance",
       retention="v|Audit and request records: at least 1 year (processing log). Suppression keeps hashes only", deletion="v|Append-only audit; never edited",
       copies="v|Own backups to be decided", region="u|To be chosen (Mumbai suggested)", access="v|Role-separated: DPO approves deletions, a separate vault authority releases held records",
       open="Backups and hosting region."),
    # ---------------- Not yet audited ----------------
    _s("Control-plane and saas-cp-go (product backend)", GROUPS[7], "no", None,
       owner="i|Facets engineering (repo triage: High)", categories="i|User accounts, auth, audit logs, customer environment data", subjects="i|Customers' users",
       source="i|Product use", flows="u|Unknown", basis="u|Unknown", retention="u|Unknown", deletion="u|Unknown", copies="u|Unknown", region="u|Unknown", access="u|Unknown",
       open="Audit the repo."),
    _s("tenants-service, tenant-mgmt-service, tenants-ui, billing-dashboard, cp-licenses", GROUPS[7], "no", None,
       owner="i|Repo triage: High", categories="i|Tenant and customer records, signup and login, billing and licences", subjects="i|Customers",
       source="i|Signup", flows="u|Unknown", basis="u|Unknown", retention="u|Billing 8 years; rest unknown", deletion="u|Unknown", copies="u|Unknown", region="u|Unknown", access="u|Unknown",
       open="Audit; this is where tenant-mgmt's HubSpot calls would be."),
    _s("skoop, crm, prospecting, aicrm-schema", GROUPS[7], "no", None,
       owner="i|Repo triage: High", categories="i|Prospect contacts, CRM schema for the Sales-CRM agent", subjects="i|Prospects",
       source="i|Outrider-related", flows="u|HubSpot", basis="u|Unknown", retention="u|Unknown", deletion="u|Unknown", copies="u|Unknown", region="u|Unknown", access="u|Unknown",
       open="Audit; pairs with the outrider HubSpot trace."),
    _s("flow-workspace, facets-bot, aiservice, giantwheel, facets-pmo-plugin", GROUPS[7], "no", None,
       owner="i|Repo triage: High and Medium", categories="i|Org users and activity (Clerk), YouTube chat viewer names, AI prompts, on-call and progress records", subjects="i|Staff, viewers, users",
       source="i|Apps", flows="u|Clerk and others", basis="u|Unknown", retention="u|Unknown", deletion="u|Unknown", copies="u|Unknown", region="u|Unknown", access="u|Unknown",
       open="Audit each; staff data may fall outside DPDP erasure (employment records)."),
]


_MARK = re.compile(r"(?:^|(?<=\s))([viu])\|")


def _parse(cell: str):
    """Splits a cell into segments, each with its own mark. Unmarked text at the start counts as inferred (n/a: verified).
    The cell's level is its WEAKEST segment: one unknown part makes the cell show as unknown."""
    s = cell.strip()
    pieces = _MARK.split(s)  # [lead, mark, text, mark, text, ...]
    segs = []
    lead = pieces[0].strip()
    if lead:
        segs.append(("v" if lead.startswith("n/a") else "i", lead))
    for i in range(1, len(pieces), 2):
        text = pieces[i + 1].strip()
        if text:
            segs.append((pieces[i], text))
    levels = {lv for lv, _ in segs}
    cell_level = "u" if "u" in levels else "i" if "i" in levels else "v"
    return cell_level, segs


def _build():
    out = []
    for s in STORES_RAW:
        cells = {}
        for key, label in FIELDS:
            level, segs = _parse(s["cells"].get(key, "u|Not yet looked at"))
            if key == "open":  # a to-do note, not a fact: shown neutral and not counted
                level, segs = "n", [("n", " ".join(t for _, t in segs))]
            cells[key] = dict(label=label, level=level, segs=segs, text=" ".join(t for _, t in segs))
        counts = {l: sum(1 for k, c in cells.items() if c["level"] == l and k != "open") for l in "viu"}
        out.append(dict(name=s["name"], group=s["group"], auto=s["auto"], connector=s["connector"], cells=cells,
                        counts=counts, retention=cells["retention"]["text"], subjects=cells["subjects"]["text"],
                        status="unknown" if counts["u"] > 6 else "inferred" if counts["u"] > 2 else "confirmed"))
    return out


# Stores set aside for now: shown collapsed under "Parked" and left out of the main list. Remove a name to bring it back.
PARKED = {"Smartlead"}
# Stores closed for now, with why. Shown under "Parked" with the note; the erasure desk opens no tasks for them.
CLOSED = {"Ad platforms: uploaded company lists (LinkedIn, Meta, Google, OpenAI)":
          "Closed for now (2026-12-21): ad platforms hold company-level lists only, no names, emails or phones. The desk "
          "opens no ad tasks on an erasure (ERASURE_DESK_AD_TASKS=1 turns them back on). Revisit if a contact-based list "
          "or person-level ad data is ever found."}

STORES = _build()
for _s_ in STORES:
    _s_["parked"] = _s_["name"] in PARKED or _s_["name"] in CLOSED
    _s_["closed_note"] = CLOSED.get(_s_["name"])

DECISIONS = [
    "Smartlead block list: it needs the plain email, but we want to keep only a hash. Keep a plain email there or accept possible re-contact?",
    "Praxis command and tool logs have a 90-day TTL but logs need 1 year. Raise it, or confirm these are not processing logs?",
    "Which ClickUp spaces hold prospect or customer data?",
    "Phone numbers in HubSpot: the user says Apollo and Exa, but outrider's code says Apollo does not reveal personal phones. Which feature supplies them?",
    "Apollo contract: the user says it lets Facets act on Apollo's deletions and opt-outs. How do we receive those deletions?",
    "Website consent: visitor tags (LinkedIn, AdRoll, RB2B, Hotjar, HubSpot) fire for Indian visitors before any choice. Switch India to default-deny?",
    "Website form leads also go to Slack (#signups, #leads) with name and email. Clean those on erasure, or stop sending the email?",
    "Is Techyon's users' data handled on their instruction only (Facets as processor)?",
    "Who holds laptops exports and Drive sheets with contact lists, and is there device management?",
    "Smartlead unsubscribe does not reach HubSpot today. Close that gap before deletion work?",
    "Hosting region for Erasure Desk and the held-records vault (Mumbai suggested)?",
]
