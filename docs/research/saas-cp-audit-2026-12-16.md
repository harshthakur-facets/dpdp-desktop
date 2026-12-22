# saas-cp: DPDP Act 2023 / DPDP Rules 2025 configuration audit

Date: 16 Dec 2026. Source: a local clone of `Facets-cloud/saas-cp` at commit `ee9fff2` in `~/Desktop/dpdp-audit-saas-cp` (78 files, 653 commits). The clone was only read. Pushing from it is disabled (push URL set to `DISABLED-no-push`). No secret values appear in this report.

This is a technical review of infrastructure configuration, not legal advice. The repo holds blueprint config (Facets resource JSON/mustache), not application code. Anything that depends on app code or live AWS settings is marked **Inference**.

Context: the DPDP Rules were notified in Nov 2025. Most obligations (Rule 6 safeguards, Rule 7 breach notice, retention and erasure) take effect 18 months later, around May 2027.

---

## 1. Where personal and customer data sits

| Store | Evidence | What it likely holds |
|---|---|---|
| MongoDB (k8s, 3 replicas, 50G) | `mongo/instances/control-plane.json` | One database per tenant (`{{current.uid}}`, `service/instances/control-plane.mustache:120`), plus `billing-service`, `tenant-mgmt`, `cross-control-plane`, `aiagents` (AI chat sessions, `agent.mustache:71-73`) |
| Mongo daily snapshots | `snapshot_schedule/instances/mongo-snapshots.json:8-12` | Full copies, kept 730h (~30 days) / 40 copies |
| Tenant registry | `template_input_type/instances/customers.json:3` | `name`, `billing_metadata`, `stripe_cust_id`, `soft_deleted` |
| S3 `customer-artifacts` (versioned) | `s3/instances/customer-artifacts.json:11-13` | Customer files |
| S3 `state`, `artifact`, `deployment-context` | `s3/instances/*.json` | Terraform state for customer infra. **Inference:** this can include customer secrets and endpoints |
| Loki logs on S3 | `log_collector/instances/loki.json`, `s3/instances/loki.json` | App logs (emails, IPs, request data) |
| Tempo traces | `helm/instances/grafana-tempo.json:34-36` | Spans, with `log_received_spans` enabled |
| Employee emails in config | `service/instances/control-plane.mustache:194` | `ADMIN_USER_LIST`: 12 named @facets.cloud addresses committed to git |

## 2. Earlier cloud findings, checked again locally

| # | Earlier finding | Result | Evidence |
|---|---|---|---|
| 1 | Plaintext `ENCRYPTION_KEY` in stack.json | **Confirmed** | `stack.json:165-170`. Marked `"secret": false` and holds a real-looking 44-character value. It has been in git history since commit `1c8c732` (2025-09-04). Used by the agent service, `agent.mustache:76` |
| 2 | Plaintext ClickHouse password | **Confirmed** | `stack.json:219-224` (password, 28 chars), plus the host (`:171-176`, a `*.console.facets.cloud` host) and the username (`:45-50`). All are marked `secret: false`. The only consumer, Telegraf, is disabled (`helm/instances/telegraf.mustache:8`), but the credential stays exposed in git |
| 3 | Mongo `authenticated: false` | **Confirmed** | `mongo/instances/control-plane.json:33`. Every service uses the same connection string (`control-plane.mustache:119`, `billing-service.json:64`, `tenant-mgmt.json:64`, `cross-control-plane.json:76`, `agent.mustache:73`). Unused password variables exist (`stack.json:105-128`, all null). **Inference:** any pod in the cluster can read every tenant's database |
| 4 | Broad cross-tenant IAM | **Confirmed** | Each tenant's control-plane pod gets `IAMFullAccess`, `SecretsManagerReadWrite` (all secrets in the account), `AmazonVPCFullAccess`, `Route53FullAccess`, full ECR access, and `sts:AssumeRole` on `*` (`control-plane.mustache:23-58`, `iam_policy/instances/assume-role-policy.json:15-21`). Per-tenant release-pod roles get read-write on the **whole** shared state, artifact and customer-artifacts buckets, with no tenant prefix (`aws_iam_role/instances/rp-irsa.mustache:17-36`). Only Secrets Manager is scoped per tenant (`rp-policy.mustache:20-27`) |
| 5 | Broad ClusterRole access | **Confirmed** | Each tenant SA gets a cluster-wide `edit` ClusterRoleBinding (`k8s_resource/instances/cluster-role-binding.mustache:14-28`), which can read Secrets in every namespace. `release-pod-cr` allows create/get/list/delete on `secrets` and `namespaces` cluster-wide (`release-pod-cr.json:57-73`), bound per tenant (`release-pod-crb.mustache`). The admission policy that would limit this is **disabled** (`release-pod-guard.json:6`). Also `control-plane-crd-editor.json:16-24` grants `*/*` on `iac.facets.cloud` |
| 6 | No erasure path | **Confirmed in infra (inference for app)** | Tenant deletion is only a `soft_deleted` flag that disables some resources. The per-tenant Mongo DB is never dropped. Two per-tenant ClusterRoleBindings are hard-coded `"disabled": false` and survive deletion (`cluster-role-binding.mustache:9`, `control-plane-crd-editor-binding.mustache:9`). `customer-artifacts` is versioned with no lifecycle rule, so deleted objects stay as old versions indefinitely |
| 7 | No 1-year log retention | **Confirmed as not configured** | Loki has an empty `spec` and no retention or lifecycle setting (`log_collector/instances/loki.json:12-16`, `s3/instances/loki.json`). Snapshots are kept ~30 days. Telegraf's ClickHouse TTL is 30 days (`telegraf.mustache:66`, disabled). The Tekton cleanup job removes old TaskRuns and pods every 12h (`tekton-pod-cleanup.json:102`). **Inference:** actual retention is whatever the module defaults to, and nothing here guarantees one year |
| 8 | No breach alerts | **Confirmed** | All active alerts cover availability only: crashes, disk, release failures (`alert_group/instances/*.json`). The only log-based rules are placeholders (`app="foo"`) and are disabled (`loki_alerting_rules/instances/cp-log-based-alerts.json`). There are no rules for auth failures, secret access, data export, or CloudTrail/GuardDuty, and no security receiver (`infra-alerts.json`: `webhook: false`) |
| 9 | Public admin endpoints | **Confirmed at routing level** | The live ingress is `private: false, basicAuth: false` (`ingress/instances/saas-cp-ingress.mustache:8-9`). It routes every tenant's `/actuator` (`:126-131`), `/swagger` (`:66`), `/v3/api-docs` (`:132`), `/wetty` web terminal (`:102`) and `/tunnel` (`:96`) to the internet. `billing-service` and `cross` are on public subdomains (`:163-174`). The Kubernetes dashboard has `disable_auth: true` (`ingress/instances/tools.json:52-60`). **Inference:** whether the apps add their own auth isn't visible here |

## 3. New findings the earlier read missed

1. **Third-party sharing (processors).** Data likely flows to OpenAI and Anthropic (AI agent chats, `agent.mustache:69-70`, `control-plane.mustache:161`), Stripe (`control-plane.mustache:163-168`), HubSpot and AWS SES (signup emails, `tenant-mgmt.json:68-71`), a disposable-email check API (`tenant-mgmt.json:70`), Slack, GitHub, GitLab and Bitbucket apps, Google OAuth, and **Hotjar session recording** (`control-plane.mustache:157`). Each needs a processor contract and a mention in the privacy notice. Hotjar may record user screens. **Inference:** what each service receives depends on app code.
2. **Cross-border transfer.** The region is hard-coded to `us-east-2` (`control-plane.mustache:139-140`), with images in `us-east-1` and `FACETS_AWS_REGION` set to a `us-*` value (`stack.json:237-242`). There is no India region. Section 16 currently allows transfers unless a country is restricted, so this is a disclosure and contract item, not a violation today.
3. **A single AI agent serves all tenants.** It holds internal URLs for every tenant's control plane (`agent.mustache:97-99`) and shares one Mongo database. A compromise of that one service exposes every tenant.
4. **Production services run with the `dev` profile.** `SPRING_PROFILES_ACTIVE: dev` in `billing-service.json:63` and `tenant-mgmt.json:63`. **Inference:** this may mean verbose logging or debug endpoints.
5. **Weaker TLS and transport settings.** The ELB policy is `ELBSecurityPolicy-TLS-1-2-2017-01` (`saas-cp-ingress.mustache:25`). The OTel to Tempo hop is `tls.insecure: true`, which is inside the cluster.
6. **Encryption at rest isn't declared.** No S3 bucket sets KMS or encryption, and Mongo volume encryption depends on the storage class. **Inference:** AWS default SSE-S3 probably applies, but Rule 6 asks you to show it, so declare it.
7. **A dormant, over-broad policy exists.** `iam_policy/instances/release-pod-iam.json` grants `iam:*`, `s3:*`, `ec2:*`, `route53:*` on `*`. No role in this repo references it. Delete it, or confirm it isn't attached in AWS.
8. **Supply chain (disabled).** Telegraf would download a binary from a personal GitHub account (`telegraf.mustache:25`).

## 4. Fix list, mapped to DPDP

| Priority | Fix | DPDP hook |
|---|---|---|
| P0 | Rotate `ENCRYPTION_KEY` and the ClickHouse password. Mark them `secret: true`. Purge them from git history | Rule 6(1)(a) |
| P0 | Turn on Mongo auth with a separate user per service, or per tenant DB | Rule 6(1)(b) access control |
| P0 | Take `/actuator`, `/swagger`, `/v3/api-docs`, `/wetty`, `/tunnel` and the k8s dashboard off the public ingress | Rule 6 |
| P1 | Scope tenant IAM (tenant S3 prefixes, no IAMFullAccess or SecretsManagerReadWrite). Replace cluster `edit` with namespaced roles. Enable `release-pod-guard` | Rule 6(1)(b) |
| P1 | Set Loki and audit logs to at least 1 year, and add CloudTrail | Rule 6(1)(e), Rule 8(3) |
| P1 | Add security alerts (auth anomalies, secret reads, bulk export) to an on-call receiver, plus a 72-hour breach runbook | Rule 7 |
| P1 | Build tenant hard-delete: drop the Mongo DB, add an S3 lifecycle for old versions, remove the RBAC bindings, and let snapshots age out | Sec 8(7), Rule 8 |
| P2 | Sign processor contracts and update the privacy notice for OpenAI, Anthropic, Stripe, HubSpot, SES, Hotjar and Slack. Add a Hotjar consent gate | Sec 5, 8(2) |
| P2 | Document the US hosting, and decide whether India data needs an `ap-south-1` option | Sec 16 |
| P2 | Declare KMS encryption on buckets and volumes. Switch to a current TLS policy. Move services off the `dev` profile | Rule 6(1)(a) |
