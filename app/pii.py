"""Finds personal data in free text (HubSpot notes, ClickUp comments, Slack messages, emails).

Uses Microsoft Presidio (MIT) when installed:
    pip install presidio-analyzer && python -m spacy download en_core_web_sm
Falls back to simple email and phone patterns when Presidio is not installed, so the app still runs.
Set ERASURE_DESK_SPACY_MODEL to use a different spaCy model (e.g. en_core_web_lg for better accuracy).
"""

from __future__ import annotations

import os
import re

from app.vendored.facets_redaction import redact_transcript

ENTITIES = ["PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", "LOCATION", "IP_ADDRESS", "IN_AADHAAR", "IN_PAN"]
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE = re.compile(r"\+?\d[\d\s().-]{8,}\d")
_engine = None
_engine_tried = False


def _get_engine():
    global _engine, _engine_tried
    if _engine_tried:
        return _engine
    _engine_tried = True
    try:
        from presidio_analyzer import AnalyzerEngine
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        model = os.environ.get("ERASURE_DESK_SPACY_MODEL", "en_core_web_sm")
        nlp = NlpEngineProvider(nlp_configuration={
            "nlp_engine_name": "spacy", "models": [{"lang_code": "en", "model_name": model}]}).create_engine()
        _engine = AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
    except Exception:  # Presidio or the model is not installed
        _engine = None
    return _engine


def engine_name() -> str:
    return "Presidio" if _get_engine() else "basic patterns (install Presidio for names and more)"


def find_pii(text: str) -> list[dict]:
    """Returns [{'type': 'PERSON', 'start': 3, 'end': 12, 'score': 0.85}] with no matched text included."""
    eng = _get_engine()
    if eng:
        res = eng.analyze(text=text, language="en", entities=ENTITIES)
        return [{"type": r.entity_type, "start": r.start, "end": r.end, "score": round(r.score, 2)} for r in res]
    out = [{"type": "EMAIL_ADDRESS", "start": m.start(), "end": m.end(), "score": 1.0} for m in _EMAIL.finditer(text)]
    out += [{"type": "PHONE_NUMBER", "start": m.start(), "end": m.end(), "score": 0.6} for m in _PHONE.finditer(text)]
    return out


def mask_pii(text: str) -> str:
    """Replaces personal data and secrets with placeholders. Use before sending text to any third party."""
    text, _ = redact_transcript(text)
    spans = sorted(find_pii(text), key=lambda s: -s["start"])
    for s in spans:
        text = text[:s["start"]] + f"[{s['type']}]" + text[s["end"]:]
    return text
