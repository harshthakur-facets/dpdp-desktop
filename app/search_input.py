"""What the person typed: any detail about someone, in any mix, in the one box or under "More details".

    "asha.rao@example.com"                        -> one email
    "Asha Rao, +91 98000 00101"                   -> a name and a phone
    "Asha Rao, company: Acme Cloud, city: Pune"   -> a name and two details
    "user_id: u1"  /  "linkedin.com/in/asha-rao"  -> an ID, a profile link
    "a1b2-9f3e"                                   -> a bare value, looked for in every field

Items are split on commas, semicolons and new lines. "key: value" (or key=value) names the field. Emails are found by
their @, phone numbers by having at least 8 digits, a run of two or more words is a name, and anything else is a bare value.
"""

from __future__ import annotations

import re

from app import details as det

_EMAIL = re.compile(r"[^\s,;<>()\"':=]+@[^\s,;<>()\"']+\.[^\s,;<>()\"']+")
_PHONE = re.compile(r"\+?\(?\d[\d\s\-.()]{6,}\d")
_PAIR = re.compile(r"^\s*([A-Za-z][\w .\-]{0,40}?)\s*[:=](?!//)\s*(.+?)\s*$")


def parse(text: str) -> dict:
    emails, phones, names, details = [], [], [], []

    def name_or_value(part: str):
        part = " ".join(part.split()).strip(" .")
        if len(re.sub(r"\W", "", part)) < 2:
            return
        ws = part.split()
        if len(ws) >= 2 and not any(c.isdigit() for c in part):
            if part.lower() not in [n.lower() for n in names]:
                names.append(part)
        else:
            details.append(det.make("", part))

    for seg in re.split(r"[,;\n]+", text or ""):
        pair = _PAIR.match(seg)
        if pair:
            key, value = det.norm_key(pair.group(1)), pair.group(2).strip()
            if key == "email" and _EMAIL.search(value):
                emails += [e.strip(".").lower() for e in _EMAIL.findall(value)]
            elif key == "phone":
                phones.append(value)
            elif key == "name":
                names.append(" ".join(value.split()))
            else:
                details.append(det.make(pair.group(1), value))
            continue
        emails += [e.strip(".").lower() for e in _EMAIL.findall(seg)]
        rest = _EMAIL.sub("  |  ", seg)
        words_ = []
        for token in rest.split():
            if det._URL.search(token):
                details.append(det.make("url", token))
            else:
                words_.append(token)
        rest = " ".join(words_)
        for m in _PHONE.findall(rest):
            if len(re.sub(r"\D", "", m)) >= 8 and not re.search(r"[A-Za-z_]" + re.escape(m), rest):
                phones.append(" ".join(m.split()))
                rest = rest.replace(m, "  |  ", 1)
        for part in rest.split("|"):
            name_or_value(part)
    return {"emails": list(dict.fromkeys(emails)), "phones": list(dict.fromkeys(phones)),
            "names": list(dict.fromkeys(names)), "details": details}


def label(req) -> str:
    """How a request is shown in lists and headings: its email, else its name, phone or first detail (masked if secret)."""
    if req["email"]:
        return req["email"]
    from app import db
    seeds = db.seeds(req)
    if seeds["names"]:
        return seeds["names"][0]
    if req["phone"]:
        return req["phone"]
    d = next(iter(seeds["details"]), None)
    return f"{det.label(d)}: {d['shown']}" if d else "unnamed request"


def searched_by(req) -> list[str]:
    """The kinds of thing this request was searched by, besides an email."""
    from app import db
    seeds = db.seeds(req)
    out = (["name"] if seeds["names"] else []) + (["phone"] if req["phone"] else [])
    return out + [det.label(d) for d in seeds["details"]]
