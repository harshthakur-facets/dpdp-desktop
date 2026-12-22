"""How a record's email is compared with the requester's. Names are never used to match, only emails and phones.

exact : same address, ignoring upper/lower case and spaces.
plus  : the same mailbox written with a +tag (asha+news@x.com and asha@x.com). Probably the same person, so it is
        planned as a LOW confidence match: labelled weak so a human can untick it.
"""

from __future__ import annotations


GMAIL = {"gmail.com", "googlemail.com"}


def normalise(email: str) -> str:
    return (email or "").strip().lower()


def _split(email: str) -> tuple[str, str]:
    local, _, domain = normalise(email).partition("@")
    return local, domain


def _gmail_fold(local: str, domain: str) -> tuple[str, str]:
    """Gmail ignores dots in the name part and treats googlemail.com as gmail.com: n.isha@ and nisha@ are one mailbox."""
    if domain in GMAIL:
        return local.replace(".", ""), "gmail.com"
    return local, domain


def email_relation(candidate: str, requester: str):
    """'exact', 'plus' or None."""
    c, r = normalise(candidate), normalise(requester)
    if not c or not r or "@" not in c or "@" not in r:
        return None
    if c == r:
        return "exact"
    (cl, cd), (rl, rd) = _gmail_fold(*_split(c)), _gmail_fold(*_split(r))
    if (cl, cd) == (rl, rd):
        return "exact"
    if cd == rd and cl.split("+")[0] == rl.split("+")[0] and ("+" in cl or "+" in rl):
        return "plus"
    return None


# --- finding and removing a person inside free text -------------------------------------------------------------
# A plain "email in text" test is wrong: masha.rao@x.com contains asha.rao@x.com. The address must stand alone.
import re  # noqa: E402


def email_pattern(email: str):
    return re.compile(r"(?<![\w.+-])" + re.escape(normalise(email)) + r"(?![\w-]|\.\w)", re.I)


def phone_pattern(phone: str):
    """Matches the number however it is written (spaces, dashes, dots, brackets, with or without +country code).
    Needs at least 10 digits: shorter strings are not safe to match on."""
    d = re.sub(r"\D", "", phone or "")[-10:]
    if len(d) < 10:
        return None
    core = r"[\s().-]{0,2}".join(d)
    # a leading +country code, or the national trunk 0 (098000 00222), may come before the ten digits
    return re.compile(r"(?<!\d)(?:\+\d{1,3}[\s.-]*|0{1,2}[\s.-]*)?\(?" + core + r"(?!\d)")


def mentions(text: str, email: str | None = None, phone: str | None = None) -> bool:
    if email and "@" in email and email_pattern(email).search(text or ""):
        return True
    p = phone_pattern(phone) if phone else None
    return bool(p and p.search(text or ""))


def redact_text(text: str, email: str | None = None, phone: str | None = None, mark: str = "[redacted]") -> str:
    if email and "@" in email:
        text = email_pattern(email).sub(mark, text)
    p = phone_pattern(phone) if phone else None
    return p.sub(mark, text) if p else text


def record_mentions(value, email: str | None = None, phone: str | None = None) -> bool:
    """Looks in every text field of a record (any depth), one field at a time."""
    if isinstance(value, dict):
        return any(record_mentions(v, email, phone) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(record_mentions(v, email, phone) for v in value)
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        return mentions(str(value), email, phone)
    return False


_EMAIL_IN_TEXT = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_IN_TEXT = re.compile(r"(?<![\w])\+?\d[\d\s().-]{8,}\d(?!\d)")


def extract_emails(text: str) -> list:
    return sorted({normalise(m.rstrip(".")) for m in _EMAIL_IN_TEXT.findall(text or "")})


def extract_phones(text: str) -> list:
    return sorted({m.strip() for m in _PHONE_IN_TEXT.findall(text or "") if len(re.sub(r"\D", "", m)) >= 10})


def base_email(email: str) -> str:
    """asha+news@x.com -> asha@x.com: the mailbox without the +tag. Used to say 'same person' for grouping."""
    local, domain = _gmail_fold(*_split(email))
    return f"{local.split('+')[0]}@{domain}" if domain else normalise(email)


def words(text: str) -> list:
    """Lower-cased words in any script. Letters, digits and combining marks (the vowel signs of Hindi, Tamil and so on)
    stay inside a word; everything else separates words."""
    import unicodedata
    out, cur = [], []
    for ch in unicodedata.normalize("NFKC", text or "").casefold():
        if ch.isalnum() or unicodedata.category(ch).startswith("M"):
            cur.append(ch)
        elif cur:
            out.append("".join(cur))
            cur = []
    if cur:
        out.append("".join(cur))
    return out
