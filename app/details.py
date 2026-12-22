"""Any detail about a person: company, job title, city, profile link, user or contact ID, API key id, any "key: value".

Each store offers its records' fields; this module says which records hold which details and how sure that is.

  * Sure (ticked): an ID, key or profile link that matches a whole field exactly and points at no more than one person,
    or a phone number AND a name on the same record.
  * Weak (labelled; ticked like the rest, the approver can untick): a name, phone, company, title, city or other value on its own, or several of the soft ones.
    More of them on one record puts it higher in the list, but does not tick it.

Secret-looking values (keys, tokens, passwords) are never stored, logged or shown: only their hash (to match on) and a
masked form (to recognise them by).
"""

from __future__ import annotations

import hashlib
import re

from app.matching import words

_URL = re.compile(r"(?i)^(https?://|www\.)|linkedin\.com/")
_SECRET_KEY = re.compile(r"(?i)(secret|token|passw|api.?key$|^key$|private|credential|authorization|bearer)")
_SECRET_VALUE = re.compile(r"(?i)^(sk|pk|rk|pat|ghp|gho|xox[abp]|akia|eyj|bearer)[-_a-z0-9.]{12,}$")

# what the person may call a field -> the field names it can be in the stores (compared without spaces and punctuation)
FIELDS = {
    "company": ["company", "companyname", "organisation", "organization", "account"],
    "title": ["title", "jobtitle", "role", "designation"],
    "city": ["city", "town", "address", "location"],
    "url": ["linkedin", "linkedinurl", "hslinkedinurl", "linkedinbio", "profileurl", "website", "url"],
    "userid": ["userid", "appuserid"],
    "id": ["id"],
}
SYNONYMS = {"jobtitle": "title", "designation": "title", "role": "title", "companyname": "company", "organisation": "company",
            "organization": "company", "org": "company", "town": "city", "location": "city", "address": "city",
            "linkedin": "url", "linkedinurl": "url", "profile": "url", "profileurl": "url", "link": "url",
            "mobile": "phone", "phonenumber": "phone", "tel": "phone", "fullname": "name", "mail": "email",
            "emailaddress": "email", "user": "userid", "recordid": "id"}
# "hubspot id", "contact id" ... name one store's own record id
RECORD_ID = {"hubspotid": "hubspot", "contactid": "hubspot", "praxisid": "praxis", "leadid": "smartlead"}


def norm_key(key: str) -> str:
    k = re.sub(r"[^a-z0-9]", "", (key or "").lower())
    return SYNONYMS.get(k, k)


def norm_value(v) -> str:
    """Compared loosely: case, spacing, and for links the scheme, www and trailing slash do not matter."""
    s = " ".join(str(v).split()).casefold()
    if _URL.search(s):
        s = re.sub(r"^https?://", "", s).split("?")[0].rstrip("/")
        s = re.sub(r"^www\.", "", s)
    return s


def digest(v) -> str:
    return hashlib.sha256(norm_value(v).encode()).hexdigest()


def is_secret(key: str, value: str) -> bool:
    return bool(_SECRET_KEY.search(key or "") or _SECRET_VALUE.match((value or "").strip()))


def looks_like_id(value: str) -> bool:
    v = (value or "").strip()
    return bool(_URL.search(v) or (" " not in v and len(v) >= 6 and (any(c.isdigit() for c in v) or "_" in v or "-" in v)))


def make(key: str, value: str) -> dict:
    """One detail as it is kept on the request. key "" means a bare value typed in the box."""
    k, v = norm_key(key), " ".join((value or "").split())
    if not k and _URL.search(v):
        k = "url"
    if is_secret(key, v):
        return {"key": k or "secret", "hash": digest(v), "shown": f"{v[:3]}…({len(v)} characters)", "secret": True}
    return {"key": k, "value": v, "hash": digest(v), "shown": v}


def label(d: dict) -> str:
    names = {"url": "profile link", "userid": "user ID", "id": "ID", "": "value", "title": "job title"}
    return names.get(d["key"], d["key"])


def _flat(rec: dict, prefix: str = ""):
    for k, v in (rec or {}).items():
        if isinstance(v, dict):
            yield from _flat(v, prefix + k)
        elif isinstance(v, (list, tuple)):
            for x in v:
                if isinstance(x, dict):
                    yield from _flat(x, prefix + k)
                elif x not in (None, ""):
                    yield k, str(x)
        elif v not in (None, "") and not isinstance(v, bool):
            yield k, str(v)


def _record_name(rec: dict) -> str:
    return str(rec.get("name") or f"{rec.get('firstname', '')} {rec.get('lastname', '')}").strip()


def match(d: dict, store: str, pointer: str, rec: dict) -> str | None:
    """How this record holds this detail: "exact" (an ID, key or link), "soft", or None."""
    from app.jump import fold_name
    key = d["key"]
    fields = [(re.sub(r"[^a-z0-9]", "", k.lower()), v) for k, v in _flat(rec)]
    own_id = pointer.split("#")[0].rsplit("/", 1)[-1]
    if key == "name":
        want = sorted(fold_name(d["value"]))
        return "soft" if len(want) >= 2 and sorted(fold_name(_record_name(rec))) == want else None
    if key == "phone":
        want = re.sub(r"\D", "", d["value"])[-10:]
        hit = len(want) >= 8 and any(("phone" in k or "mobile" in k) and re.sub(r"\D", "", v)[-10:] == want for k, v in fields)
        return "soft" if hit else None
    if key in RECORD_ID:
        return "exact" if store == RECORD_ID[key] and digest(own_id) == d["hash"] else None
    if key in ("company", "title", "city"):
        for k, v in fields:
            if k in FIELDS[key]:
                if digest(v) == d["hash"]:
                    return "soft"
                if "value" in d and set(words(d["value"])) <= set(words(v)):
                    return "soft"
        return None
    if key == "url":
        return "exact" if any(digest(v) == d["hash"] for k, v in fields if k in FIELDS["url"]) else None
    if d.get("secret") and any(digest(v) == d["hash"] for _, v in fields):
        return "exact"   # a key or token matches whatever the field is called
    if key:   # an ID or a custom key: the field of that name (or, for IDs, the record's own id)
        names = FIELDS.get(key, [key])
        idlike = key.endswith(("id", "key", "token", "number", "ref", "code")) or d.get("secret") or key == "secret"
        if any(k in names and digest(v) == d["hash"] for k, v in fields):
            return "exact" if idlike else "soft"
        if key == "id" and digest(own_id) == d["hash"]:
            return "exact"
        if key == "userid" and store == "praxis" and "/users/" in pointer and digest(own_id) == d["hash"]:
            return "exact"
        return None
    # a bare value: any field, whole value
    if any(digest(v) == d["hash"] for _, v in fields) or digest(own_id) == d["hash"]:
        return "exact" if looks_like_id(d.get("value", "")) or d.get("secret") else "soft"
    return None


def search(connectors, details: list) -> list:
    """Every record that holds any of the details: [{store, pointer, matched: [labels], exact: bool, owner, ...}]."""
    hits = []
    if not details:
        return hits
    for c in connectors:
        for cand in c.detail_candidates(details):
            found = [(d, how) for d in details for how in [match(d, c.name, cand["pointer"], cand["fields"])] if how]
            if not found:
                continue
            labels = {label(d) for d, _ in found}
            exact = any(how == "exact" for _, how in found) or {"phone", "name"} <= {d["key"] for d, _ in found}
            hits.append({**cand, "store": c.name, "matched": sorted(labels), "exact": exact,
                         "soft_count": len(labels)})
    # An "exact" value that points at several different people is not sure after all (short ids collide across stores).
    if len({h["owner"] for h in hits if h["exact"] and h["owner"]}) > 1:
        for h in hits:
            h["exact"] = False
    return hits
