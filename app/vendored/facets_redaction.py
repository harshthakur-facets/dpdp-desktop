"""COPIED UNCHANGED from Facets agent-factory: entities/task_dag/redaction.py (internal Facets code).
Used to mask secrets (AWS keys, bearer tokens, PEM blocks, TOKEN=... assignments) before any text is
shown, stored or sent to a third party.
"""
"""Server-side transcript redaction pass (revision C / D14).

Submit envelopes carry the worker transcript RAW; the service MUST run this
pass before the transcript is stored anywhere. Deterministic regex table —
no model in the enforcement path (D8). Each match is replaced with
``[REDACTED:<kind>]`` and counted into a redaction manifest that is stored
alongside the redacted transcript.

Patterns (per plan-revisions C):
- AWS access key ids
- bearer / authorization headers
- PEM private-key blocks
- ``*TOKEN|SECRET|PASSWORD|API_KEY*=value`` assignments
- URLs with embedded credentials (host preserved, creds cut)
"""

import logging
import re
from typing import Dict, List, Tuple

logger = logging.getLogger(__name__)

REDACTION_PASS_VERSION = 1

# Order matters: multi-line blocks first, composite header forms before
# their generic fallbacks, URL creds before assignments.
_PATTERNS: List[Tuple[str, re.Pattern]] = [
    (
        "pem_block",
        re.compile(r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----", re.DOTALL),
    ),
    (
        "bearer_token",
        re.compile(r"(?i)(?:\bauthorization\s*:\s*)?\bbearer\s+[A-Za-z0-9._~+/=-]+"),
    ),
    (
        "authorization_header",
        re.compile(r"(?i)\bauthorization\s*:\s*[^\r\n]+"),
    ),
    (
        "aws_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    (
        "url_credential",
        re.compile(r"(?<=://)[^\s/:@]+:[^\s@/]+(?=@)"),
    ),
    (
        "secret_assignment",
        re.compile(r"\b\w*(?:TOKEN|SECRET|PASSWORD|API_KEY)\w*=\S+"),
    ),
]


def redact_transcript(text: str) -> Tuple[str, Dict]:
    """Redact secrets from a transcript before storage.

    Returns ``(redacted_text, manifest)`` where the manifest records the
    pass version, per-kind match counts and the total::

        {"pass_version": 1, "counts": {"aws_key": 1, ...}, "total": 2}
    """
    counts: Dict[str, int] = {}
    redacted = text or ""
    for kind, pattern in _PATTERNS:
        redacted, n = pattern.subn(f"[REDACTED:{kind}]", redacted)
        if n:
            counts[kind] = counts.get(kind, 0) + n

    total = sum(counts.values())
    if total:
        logger.info("Transcript redaction: %d match(es) across %s", total, counts)
    return redacted, {
        "pass_version": REDACTION_PASS_VERSION,
        "counts": counts,
        "total": total,
    }
