"""Optional Claude assist for reading DPO emails.

OFF by default. Turn on with:  ERASURE_DESK_USE_CLAUDE=1  and  ANTHROPIC_API_KEY=...
Privacy: the email is masked first (names, emails, phone numbers, secrets become placeholders), so Claude
sees the wording of the request but not who sent it. Anthropic is a processor; list it in the privacy notice.
Claude only suggests. A person still chooses the request type, and every suggestion is audit-logged.
"""

from __future__ import annotations

import json
import os

from app.pii import mask_pii

MODEL = os.environ.get("ERASURE_DESK_CLAUDE_MODEL", "claude-sonnet-5-5")
PROMPT = (
    "You triage emails sent to a company's Data Protection Officer under India's DPDP Act. "
    "Personal details have been replaced with placeholders. Decide what the sender is asking for. "
    "Reply with JSON only: {\"request_type\": \"erasure\"|\"access\"|\"correction\"|\"complaint\"|\"other\", "
    "\"confidence\": 0-1, \"reason\": \"one sentence\", \"scope\": \"what data or systems they mention, or 'all'\"}.\n\n"
    "EMAIL:\n"
)


def enabled() -> bool:
    return os.environ.get("ERASURE_DESK_USE_CLAUDE") == "1" and bool(os.environ.get("ANTHROPIC_API_KEY"))


def classify_email(raw: str, client=None) -> dict | None:
    """Returns Claude's suggestion, or None when assist is off or the call fails."""
    if client is None:
        if not enabled():
            return None
        import anthropic
        client = anthropic.Anthropic()
    try:
        msg = client.messages.create(model=MODEL, max_tokens=300,
                                     messages=[{"role": "user", "content": PROMPT + mask_pii(raw)[:6000]}])
        text = "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        data = json.loads(text[text.index("{"): text.rindex("}") + 1])
        if data.get("request_type") not in ("erasure", "access", "correction", "complaint", "other"):
            return None
        return data
    except Exception:
        return None
