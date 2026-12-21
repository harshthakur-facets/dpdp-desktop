"""Turns an email sent to the DPO mailbox into a request.

For now the operator pastes the raw email into the dashboard. Later a
mailbox reader (Gmail API or a forwarding rule) will call the same function.
"""

from __future__ import annotations

import re
from email import message_from_bytes
from email import message_from_string as _unused_message_from_string  # noqa: F401
from email.utils import parseaddr

ERASE_WORDS = ("delete", "erase", "remove", "forget", "unsubscribe", "stop contacting", "erasure")
ACCESS_WORDS = ("what data", "access", "copy of", "which data", "information you hold", "data you have")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{8,}\d")


def _parse(raw: str):
    """Parses from bytes so non-Latin text (Hindi, Tamil...) in an 8-bit UTF-8 body survives."""
    return message_from_bytes(raw.strip().encode("utf-8", "surrogateescape"))


def _body_text(msg) -> str:
    """The readable text of an email. If there is no plain-text part (HTML-only mail), strip the tags from the HTML part."""
    import html as _html
    if not msg.is_multipart():
        payload = msg.get_payload(decode=True)
        text = payload.decode(errors="replace") if payload else (msg.get_payload() or "")
        return _strip_html(text) if msg.get_content_type() == "text/html" else text
    plain = [(p.get_payload(decode=True) or b"").decode(errors="replace") for p in msg.walk() if p.get_content_type() == "text/plain"]
    if any(x.strip() for x in plain):
        return "\n".join(plain)
    htmls = [(p.get_payload(decode=True) or b"").decode(errors="replace") for p in msg.walk() if p.get_content_type() == "text/html"]
    return "\n".join(_strip_html(h) for h in htmls)


def _strip_html(text: str) -> str:
    import html as _html
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    return _html.unescape(re.sub(r"<[^>]+>", " ", text))


def parse_dpo_email(raw: str) -> dict:
    """Returns sender email, subject, guessed request type and any phone number in the text."""
    msg = _parse(raw)
    sender = parseaddr(msg.get("From", ""))[1].lower()
    subject = (msg.get("Subject") or "").strip()
    body = _body_text(msg)
    if not sender:  # pasted without headers: take the first email address in the text
        m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", raw)
        sender = m.group(0).lower().rstrip(".") if m else ""
    text = f"{subject}\n{body}".lower()
    if any(w in text for w in ERASE_WORDS):
        kind = "erasure"
    elif any(w in text for w in ACCESS_WORDS):
        kind = "access"
    else:
        kind = "unclear"
    phone = PHONE_RE.search(body)
    names = [m.group(1).strip() for m in re.finditer(r"(?im)^\s*(?:my\s+)?(?:full\s+)?name\s*[:\-]\s*(.+?)\s*$", body)]
    addrs = [m.group(1).strip() for m in re.finditer(r"(?im)^\s*(?:my\s+)?(?:home\s+|postal\s+)?address\s*[:\-]\s*(.+?)\s*$", body)]
    return {"email": sender, "subject": subject[:200], "request_type": kind,
            "phone": phone.group(0).strip() if phone else "",
            "names": names[:3], "addresses": addrs[:3], "display_name": parseaddr(msg.get("From", ""))[0].strip()}


THIRD_PARTY = ("on behalf of", "my client", "my lawyer", "i am the lawyer", "power of attorney", "my parent", "my child")
AUTO_SENDERS = ("mailer-daemon", "postmaster", "noreply", "no-reply", "donotreply")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def inspect_email(raw: str) -> dict:
    """Facts the automation needs beyond the request itself: message id, whether the sender was
    authenticated by the receiving mail server, auto-replies, other addresses, third-party wording."""
    msg = _parse(raw)
    parsed = parse_dpo_email(raw)
    auth = " ".join(msg.get_all("Authentication-Results") or []).lower()
    authenticated = "dmarc=pass" in auth or ("dkim=pass" in auth and "spf=pass" in auth)
    reply_to = parseaddr(msg.get("Reply-To", ""))[1].lower()
    body = _body_text(msg)
    text = f"{parsed['subject']}\n{body}".lower()
    others = sorted({e.lower().rstrip(".") for e in EMAIL_RE.findall(body)} - {parsed["email"], "dpo@facets.cloud"})
    return {
        **parsed,
        "message_id": (msg.get("Message-ID") or "").strip() or f"nomsgid-{hash(raw) & 0xffffffff:x}",
        "authenticated": authenticated,
        "reply_to_differs": bool(reply_to) and reply_to != parsed["email"],
        "is_auto": (msg.get("Auto-Submitted", "no").lower() != "no"
                    or parsed["email"].split("@")[0] in AUTO_SENDERS
                    or any(parsed["email"].startswith(a) for a in AUTO_SENDERS)),
        "third_party": any(t in text for t in THIRD_PARTY),
        "other_emails": others,
    }
