# Facets-cloud org: repos that may hold personal data (DPDP triage)

Date: 2026-12-17. Scope: all 641 repos in the Facets-cloud org. Method: names, descriptions, languages, topics and last push date only (this session can't open file contents outside saas-cp), so ratings are educated guesses to prioritise audits.

Already audited: saas-cp, agent-factory, outrider.

## High
| Repo | Why |
|---|---|
| control-plane (Java) | Core platform backend: user accounts, auth, audit logs, customer env data |
| saas-cp-go | Active Go port of saas-cp, likely the same user/tenant data |
| tenants-service, tenant-mgmt-service, tenants-ui | Tenant/customer records, self-serve signup and login |
| billing-service, billing-dashboard, cp-licenses | Customer billing and licensing records |
| skoop (+ skoop-observability, skoop-reports) | Account research engine used by outrider, likely prospect contacts |
| crm, prospecting, aicrm-schema | CRM and HubSpot schema for the Sales-CRM agent, contact data |
| flow-workspace | Go + MongoDB + Clerk, stores org users and their activity |
| facets-bot | YouTube live chat moderation and Slack automation, viewer names and messages |
| ses-consumer (Java) | AWS SES event consumer, recipient email addresses and bounces |
| aiservice | "All AI related stuff", prompts and chat content likely |

## Medium
| Repo | Why |
|---|---|
| control-plane-ui, control-plane-ui-react | Frontend showing user data, may cache tokens or send analytics |
| cross-control-plane, cli-reports | Files user friction reports, may include user identities |
| notification-controller | Sends notifications, recipient emails or Slack IDs |
| launcher-service, demo-manager | Self-serve launch and demo projects created per user |
| facets-website-monorepo, website | Marketing site, contact and signup forms, analytics |
| tally-admin-app | Customer admin app (Go API + UI), likely user records |
| scuffmark-server, madal | Hosted services storing user votes or shared pages |
| flow, flow-hud, flow-connectors, flow-feed, flow-workflow | Store Claude session memory (sqlite), voice HUD, peer messaging |
| giantwheel, facets-pmo-plugin | Employee data: on-call rotations, developer progress updates |
| Customer-Tickets-Analysis, customer-analysis, ticket-helper, p0p1-analysis | Support ticket exports with customer contact names |
| kairos, bifrost, realm, internal-tools, mis-deployment-manager, bypass_crawler | No description; active private code, purpose unclear |

## Low
| Repo | Why |
|---|---|
| gcp-migrations, coinswitch-discovery, gnani-discovery, fourkites-discovery, facets-customer-decks, delivery-readiness-portal | Customer discovery docs may name customer contacts |
| email-templates, praxis-plugins, praxis-harness, praxis-cli-src | Praxis platform pieces; templates and SDKs, little stored data |
| expense-receipts-app, demo-apps, reference-app | Demo apps with sample data |
| security-sweep, secret-scan, cve-scanner | Scan results could leak secrets, not really personal data |
| BillBot, excellence-report-generator, release-approval-wf | Internal reports, may include names |

## Unlikely
- About 355 repos with no code language and no description: customer or test stack repos (saas-dev-demo-*, NA-*, test-*, petclinic variants, etc.). Infra config only.
- Terraform/HCL module repos (facets-modules, *-custom-modules, facets-iac*, root-modules, etc.).
- Release-binary repos (*-releases, homebrew-tap), helm charts, docker images.
- Operators and infra tools (postgresql-operator, mongodb-operator, schemahero, wireguard-operator, autoscaler, opentofu, terraform forks).
- CLIs and SDKs (raptor, facetsctl, fctl, iac-generator, facets-sdk-go, go-gitq, bx, mx).
- Dashboard web components that only read control-plane data (environment-overview, release dashboards, dora-metrics-dashboard).

## Suggested next audits
1. control-plane and saas-cp-go
2. tenants-service / tenant-mgmt-service
3. billing-service
4. skoop and crm / aicrm-schema (pairs with the outrider HubSpot trace)
5. flow-workspace, facets-bot, ses-consumer, aiservice
