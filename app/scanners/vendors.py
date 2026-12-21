"""Vendor finder: lists third-party services the code talks to. Draft sub-processor list.

Reports SDK imports, API hostnames and the NAMES of key variables. Never key values.
"""

from __future__ import annotations

import re

from app.scanners.common import iter_files, read_lines, repo_label

VENDORS = {
    "HubSpot": ["hubspot", "hubapi.com"],
    "Smartlead": ["smartlead"],
    "Apollo": ["apollo.io", "apollo_api", "apolloguard", "mixed_people"],
    "Anthropic": ["anthropic", "claude-"],
    "AWS Bedrock": ["bedrock"],
    "OpenAI": ["openai"],
    "Stripe": ["stripe"],
    "Slack": ["slack_sdk", "slack.com/api", "slack_bot", "slack_webhook"],
    "Microsoft Teams": ["graph.microsoft.com", "botframework"],
    "Hotjar": ["hotjar"],
    "AWS SES": ["ses.amazonaws", "boto3.client('ses'", "sesv2", "aws_ses"],
    "ClickUp": ["clickup"],
    "Snitcher": ["snitcher"],
    "RB2B": ["rb2b"],
    "Exa": ["exa.ai", "exa_api"],
    "TheirStack": ["theirstack"],
    "LinkedIn": ["api.linkedin.com", "linkedin_ads"],
    "GitHub": ["api.github.com", "github_app"],
    "GitLab": ["gitlab"],
    "Bitbucket": ["bitbucket"],
    "Google": ["googleapis.com", "google.oauth", "accounts.google.com"],
    "Twilio": ["twilio"],
    "SendGrid": ["sendgrid"],
    "Sentry": ["sentry_sdk", "sentry.io"],
    "New Relic": ["newrelic"],
    "Datadog": ["datadog"],
    "ClickHouse": ["clickhouse"],
    "Mattermost": ["mattermost"],
}
KEY_VAR_RE = re.compile(r"\b([A-Z][A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD|_KEY))\b")


def scan(roots: list[str]) -> dict:
    found: dict[str, dict] = {}
    for root in roots:
        repo = repo_label(root)
        for path, rel in iter_files(root):
            for n, line in enumerate(read_lines(path), 1):
                low = line.lower()
                for vendor, needles in VENDORS.items():
                    if any(nd in low for nd in needles):
                        v = found.setdefault(vendor, {"repos": set(), "files": set(), "key_vars": set()})
                        v["repos"].add(repo)
                        v["files"].add(f"{repo}/{rel}")
                        for kv in KEY_VAR_RE.findall(line):
                            v["key_vars"].add(kv)
    return {"vendors": [
        {"vendor": k, "repos": sorted(v["repos"]), "file_count": len(v["files"]),
         "example_files": sorted(v["files"])[:3], "key_vars": sorted(v["key_vars"])[:6]}
        for k, v in sorted(found.items(), key=lambda kv: -len(kv[1]["files"]))
    ]}
