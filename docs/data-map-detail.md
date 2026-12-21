# Data map detail: website, forms and tags

Audit of 2026-12-21. Same cell marks as `app/data_map.py`: **v** verified from code or config we read, **i** inferred,
**u** unknown. The short form of each entry is in the data map page (`/data-map`); this file keeps the detail behind it.
Technical summary, not legal advice.

**What was read (read-only):** the facets-cloud GitHub repos that look like websites: `facets-website-monorepo` (the live
site, last change 2026-11-12), `website` (static template, last change 2021, not live), `guided-tour` and `facets-docs`
(no forms or tags found). Shallow clones with the git remote removed. Also the public Google Tag Manager container file
the live site loads (`GTM-5QLDNLRS`), and the site's own audit notes in the repo (`apps/website/TAG-AUDIT.md`,
`COOKIE_BANNER_STATUS.md`). Nothing was changed anywhere.

## Website forms (www.facets.cloud)

| Field | Finding |
|---|---|
| System and owner | v: `facets-website-monorepo/apps/website`, Next.js on Vercel. u: business owner (marketing) unconfirmed |
| Personal data and fields | v: see the form table below. Every HubSpot post also carries the `hubspotutk` cookie, page URL and title |
| Whose data | v: visitors, leads, webinar registrants, partners, and prospects that partners submit (people who never used the site) |
| Where the data comes from | v: forms post to the site's own API (`app/api/forms/submit`, `app/api/live/[slug]/register`, `app/api/marketplace/aws-register`, `app/api/partners/*`, `app/api/bookings/notify`) |
| Where it goes next | v: HubSpot Forms API v3 (EU1 portal), Slack webhooks, Zoom webinar registrants API, AWS SES, AWS Marketplace provisioning webhook. v: the sign-up call to tenant-mgmt is switched off (`SAAS_SELF_SERVE_SIGNUP`) |
| Legal basis or consent | v: no consent object (`legalConsentOptions`) is sent to HubSpot, so HubSpot holds no consent record from the site. v: the ebook form has an "I agree to receive communications" checkbox; the lead-capture form shows a notice line only. u: whether the checkbox state reaches HubSpot |
| Retention | i: HubSpot under the schedule (personal_data). u: Slack workspace retention, Vercel log retention |
| How to delete | i: HubSpot contact (the desk's HubSpot connector) and the form submissions on it. u: Slack messages, Zoom registrants, Vercel logs by hand |
| Copies | v: HubSpot, Slack `#signups` and `#leads` (name and email in the message text), Zoom, Vercel logs (client IP logged per submission, values not logged) |
| Region | v: HubSpot EU1. u: Vercel, Slack, Zoom |
| Who can access | u: members of `#signups` and `#leads`; Vercel project members |

| Form (config id) | Fields | Goes to |
|---|---|---|
| Sign-up (`signup`) | first and last name, work email, goal, plan | HubSpot form, Slack `#signups` (name, email, goal) |
| Contact (`contact`) | first and last name, work email, message | HubSpot form, Slack `#signups` |
| Gated content (`gated-content`) | work email, hidden fields | HubSpot form |
| Demo request (`demo-request`) | work email, UTM source/medium/campaign, page URL | HubSpot form, Slack `#signups` |
| Ebook (`ebook-migration`) | first and last name, work email, company, UTM, page URL, consent checkbox | HubSpot form, Slack `#leads` |
| Newsletter (`newsletter`) | email | HubSpot form |
| Webinar registration | first and last name, work email, company | Zoom registrants API, Slack |
| Demo booking (/demo) | entered inside the HubSpot Meetings iframe | HubSpot Meetings; the site posts a Slack note with the email |
| AWS Marketplace registration | buyer contact details | HubSpot form, Slack, provisioning webhook |
| Partner portal | partner email (magic-link login by SES); partner-submitted prospect: name, email, company, relationship, notes | SES; Slack |

## Website tags (Google Tag Manager)

| Field | Finding |
|---|---|
| System and owner | v: one live container, `GTM-5QLDNLRS`, loaded from `app/layout.tsx`. v: a second, legacy container exists in another GTM account but is not on the site (per TAG-AUDIT.md). u: container owner |
| Personal data and fields | v: cookie and device ids, page views, IP-based visitor identification (RB2B names people; Snitcher and AdRoll identify companies or audiences) |
| Whose data | v: every visitor to marketing pages |
| Where the data comes from | v, from the published container: GA4 (two properties), Google Ads tag + conversion + conversion linker, LinkedIn Insight Tag, AdRoll Smart Pixel, Hotjar, HubSpot tracking script (EU1), RB2B, Snitcher radar, three paused custom HTML tags. v: Vercel Analytics in code (cookieless). i: Meta (Facebook) Pixel only through AdRoll; there is no direct Meta Pixel tag. v: Leadsy is no longer in the published container |
| Where it goes next | v: Google, LinkedIn, AdRoll, Hotjar, HubSpot, RB2B, Snitcher |
| Legal basis or consent | v: banner with Accept and Reject wired to Google Consent Mode v2. The container's default is **denied only in the EEA, UK and Switzerland, granted everywhere else including India**. For an Indian visitor every gated tag fires on the first page view, before the banner (shown after one second) is answered; Reject turns them off from then on. Tag gates: LinkedIn and AdRoll need ad_storage; Hotjar, HubSpot, RB2B, Snitcher need analytics_storage; Google tags use built-in consent. v: the banner appears on marketing routes only, not on docs pages. v: the custom `email_entered` GA event is skipped when the visitor rejected cookies and never carries the address |
| Retention | u: per vendor setting (GA4 data retention, Hotjar, RB2B, AdRoll). i: LinkedIn keeps Insight Tag data up to 180 days |
| How to delete | i: GA4 user-deletion API (needs the visitor's client id), Hotjar delete-by-user, LinkedIn/AdRoll/RB2B by request. Tying a visitor to a requester needs a cookie id the requester rarely has |
| Copies | v: each vendor |
| Region | u: per vendor |
| Who can access | u: GTM account users and each vendor account |

## Still unknown

1. India is default-granted. Whether prior consent is needed for Indian visitors is a call for counsel (DPDP s.6); the fix itself is one line in the consent-default tag.
2. What the three paused GTM tags are (earlier notes mention Apollo, Factors.ai and Leadsy; the published file does not name paused tags).
3. Whether AdRoll forwards visitors to Meta or other networks.
4. Whether HubSpot form submissions (not just contacts) are deleted when a contact is deleted, and whether the ebook checkbox value is stored.
5. Slack `#signups` / `#leads` history: who reads it and how long it is kept. Erasure currently does not touch it.
6. Zoom registrant deletion and Vercel log retention.
7. Owners: who runs the site, the GTM container and the ad accounts.
8. The old `website` repo (2021) has a contact form with no action set; confirm it is not deployed anywhere.
