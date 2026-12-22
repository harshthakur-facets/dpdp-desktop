"""The jumping search.

A request gives us whatever the person knew: an email, sometimes only a name, a phone, or just an address. One field is
rarely enough, so the search starts from each thing given, finds records, reads the identifiers on those records (another
email, a phone, an address, an account id) and hops on to more records, down several branches. Every record it reaches is
tagged with HOW it was reached (the chain of hops) and a score from 0 to 1 (the weakest hop counts).

This module only finds and tags. It never changes anything. The plan it feeds still stops at the human approval.

Why it is conservative (hopping too far deletes the wrong person):
  * Strong identifiers expand automatically: an exact email, an account id, a record that points at another record.
  * Weak identifiers (name, phone, address) only ever give "possible" records, marked weak. A record is "high"
    (pre-ticked) only if every hop on its chain is strong and the score is at least HIGH.
  * A weak identifier is followed from a trusted record only to records of the same person. A record that carries a
    different person's email is a different person, so we never hop onto it through a shared phone or address.
  * A weak value found on more than MAX_PEOPLE different people (a switchboard, a family or office number, a very common
    name) is not followed at all, and the report says so.
  * At most MAX_JUMPS identifier hops from the start, at most MAX_CANDIDATES records (both in app/settings.py); if the cap is hit the plan says so.
"""

from __future__ import annotations

import heapq
import re
from dataclasses import dataclass, field

from app.matching import base_email, email_relation, normalise, words

HIGH = 0.85
from app import settings  # noqa: E402

MAX_JUMPS = settings.get("max_jumps")
MAX_CANDIDATES = settings.get("max_candidates")
MAX_PEOPLE = settings.get("max_people")
MAX_RECORDS_PER_VALUE = settings.get("max_records_per_value")

EDGE = {"email": 1.0, "plus": 0.6, "alias": 0.8, "account": 0.95, "association": 0.95, "text_email": 0.9, "text_phone": 0.5}
WEAK = {"phone": (0.6, 0.25), "address": (0.55, 0.25), "name": (0.4, 0.25)}   # (value belongs to one person, to several)


def _digits(s: str) -> str:
    d = re.sub(r"\D", "", s or "")
    return d[-10:] if len(d) >= 10 else ""


def _tokens(s: str) -> frozenset:
    return frozenset(words(s))


def fold_name(s: str) -> list:
    """The words of a name, compared the way a person would: case and Latin accents ignored (Rodríguez = rodriguez).
    Marks in other scripts (Hindi vowel signs and so on) are part of the letter and stay."""
    import unicodedata
    out = []
    for w in words(s):
        if w.isdigit():
            continue
        d = unicodedata.normalize("NFKD", w)
        base = "".join(ch for ch in d if not unicodedata.combining(ch))
        out.append(base if base.isascii() else w)
    return out


def _name(s: str) -> str:
    """A name as a key: its words folded and sorted, so "Bloch David" and "david bloch" are the same name."""
    t = fold_name(s)
    return " ".join(sorted(t)) if len(t) >= 2 else ""


def mask(kind: str, value: str) -> str:
    """Enough for a reviewer to recognise the identifier, not the value itself."""
    v = value or ""
    if kind == "email" or "@" in v:
        local, _, dom = v.partition("@")
        return f"{local[:1]}***@{dom}"
    if kind == "phone":
        return "phone ending " + re.sub(r"\D", "", v)[-2:]
    if kind == "name":
        return "name " + " ".join(w[:1].upper() + "." for w in v.split())
    if kind == "address":
        t = v.split()
        return f"address starting '{' '.join(t[:2])}…'"
    return f"{kind} {v[:3]}…"


@dataclass
class Cand:
    rec: object
    score: float
    hops: list
    action: str


@dataclass
class Result:
    cands: dict = field(default_factory=dict)
    stats: dict = field(default_factory=dict)
    common_phones: set = field(default_factory=set)


def run(connectors, emails: list, phone: str = "", names=(), addresses=()) -> Result:
    recs = [r for c in connectors for r in c.iter_records()]
    own = {r.own_id: r for r in recs if r.own_id}
    kids: dict = {}
    for r in recs:
        for l in r.links:
            kids.setdefault(l, []).append(r)

    def person(r):
        if r.emails and r.emails[0]:
            return base_email(r.emails[0])
        if r.names and _name(r.names[0]):
            return "name:" + _name(r.names[0])
        for l in r.links:
            p = own.get(l)
            if p is not None and p is not r:
                return person(p)
        return None

    by_email, by_base, by_phone, by_name, by_acct, addr = {}, {}, {}, {}, {}, []
    for r in recs:
        for e in r.emails:
            if e:
                by_email.setdefault(normalise(e), []).append((r, False))
                by_base.setdefault(base_email(e), []).append(r)
        for e in r.text_emails:
            by_email.setdefault(normalise(e), []).append((r, True))
        for p in r.phones:
            if _digits(p):
                by_phone.setdefault(_digits(p), []).append((r, False))
        for p in r.text_phones:
            if _digits(p):
                by_phone.setdefault(_digits(p), []).append((r, True))
        for n in r.names:
            if _name(n):
                by_name.setdefault(_name(n), []).append((r, False))
        for i in r.ids:
            by_acct.setdefault(i, []).append((r, False))
        for a in r.addresses:
            if len(_tokens(a)) >= 3:
                addr.append((r, _tokens(a)))
    per = {id(r): person(r) for r in recs}

    res = Result(stats={"too_common": [], "too_short": [], "not_followed": 0, "capped": False, "max_jumps_used": 0})
    cand: dict = {}
    reached: dict = {}               # pointer -> best score, including held records (used only for their children)
    trusted = {base_email(e) for e in emails}
    seen_ids: set = set()
    heap: list = []
    seq = [0]

    def push(score, kind, value, jumps, hops, trusted_src, edge):
        seq[0] += 1
        heapq.heappush(heap, (-score, seq[0], kind, value, jumps, hops, trusted_src, edge))

    def reach(r, score, hop, hops, jumps, action, via_text=False):
        if score <= reached.get(r.pointer, 0):
            return
        reached[r.pointer] = score
        hop = {**hop, "to": r.pointer}
        chain = hops + [hop]
        if not r.held:
            if len(cand) >= MAX_CANDIDATES and r.pointer not in cand:
                res.stats["capped"] = True
                return
            old = cand.get(r.pointer)
            if old is None or score > old.score:
                cand[r.pointer] = Cand(r, score, chain, action)
        if score >= HIGH and not via_text and per[id(r)]:
            trusted.add(per[id(r)])
        if via_text:
            return                      # a shared record someone else owns: never a springboard
        for k in kids.get(r.own_id, []) if r.own_id else []:
            reach(k, min(score, EDGE["association"]), {"via": "association", "score": EDGE["association"],
                  "text": f"{k.record_type} {k.pointer} belongs to {r.pointer}"}, chain, jumps, k.action)
        res.stats["max_jumps_used"] = max(res.stats["max_jumps_used"], jumps)
        if jumps >= MAX_JUMPS:
            return
        for e in r.emails:
            if e and ("email", normalise(e)) not in seen_ids:
                push(min(score, EDGE["alias"]), "email", normalise(e), jumps + 1, chain, False, "alias")
        for i in r.ids:
            if ("account", i) not in seen_ids:
                push(min(score, EDGE["account"]), "account", i, jumps + 1, chain, False, "account")
        if score >= 0.8:
            for kind, vals in (("phone", r.phones), ("address", r.addresses), ("name", r.names)):
                for v in vals:
                    if v and (kind, v) not in seen_ids:
                        push(score, kind, v, jumps + 1, chain, True, kind)
        elif r.phones or r.addresses or r.names:
            res.stats["not_followed"] += 1   # weak identifiers on an uncertain record are not hopped from

    def follow(kind, value, score, jumps, hops, trusted_src, edge):
        key = (kind, normalise(value) if kind == "email" else value)
        if kind in WEAK:   # a name or phone the person GAVE is searched in full even if a trusted record already led
            key = key + (trusted_src,)   # to it (that hop only looks at the same person's records)
        if key in seen_ids:
            return
        seen_ids.add(key)
        label = mask(kind, value)
        origin = "given in the request" if not hops else f"found on {hops[-1]['to']}"
        if kind in ("email", "account"):
            for r, is_text in (by_email.get(normalise(value), []) if kind == "email" else by_acct.get(value, [])):
                if is_text:
                    w = EDGE["text_email"]
                    reach(r, min(score, w), {"via": "text_email", "score": w, "text": f"{label} ({origin}) is mentioned in {r.pointer}"},
                          hops, jumps, "redact", True)
                else:
                    w = EDGE[edge] if kind == "email" else EDGE["account"]
                    hop = {"via": edge if kind == "email" else "account", "score": w,
                           "text": f"{label} ({origin}) matched {r.pointer}"}
                    reach(r, min(score, w), hop, hops, jumps, r.action)
            if kind == "email":
                for r in by_base.get(base_email(value), []):
                    for e in r.emails:
                        rel = email_relation(e, value)
                        if rel:
                            w = EDGE["plus"] if rel == "plus" else EDGE["email"]
                            reach(r, min(score, w), {"via": rel, "score": w,
                                  "text": f"{label} ({origin}): same mailbox ({'+tag' if rel == 'plus' else 'dots or googlemail'}) on {r.pointer}"}, hops, jumps, r.action)
            return
        # weak identifier
        if kind == "phone":
            hits = list(by_phone.get(_digits(value), []))
        elif kind == "name":
            hits = list(by_name.get(_name(value), []))
        else:
            seed = _tokens(value)
            hits = [(r, False) for r, t in addr if len(seed) >= 3 and (seed <= t or t <= seed)]
        owners = {per[id(r)] for r, tx in hits if not tx and per[id(r)]}
        if len(owners) > MAX_PEOPLE or len(hits) > MAX_RECORDS_PER_VALUE:
            res.stats["too_common"].append(f"{label}: on {len(owners)} different people, not followed")
            if kind == "phone":
                res.common_phones.add(_digits(value))
            return
        if trusted_src:   # from a trusted record: only that same person's other records, never a different person
            hits = [(r, tx) for r, tx in hits if per[id(r)] is None or per[id(r)] in trusted]
            owners = {per[id(r)] for r, tx in hits if not tx and per[id(r)]}
        one, many = WEAK[kind]
        for r, is_text in hits:
            if is_text:
                w, act, via = EDGE["text_phone"], "redact", "text_phone"
            else:
                w, act, via = (one if len(owners) <= 1 else many), r.action, kind
            reach(r, min(score, w), {"via": via, "score": w,
                  "text": f"{label} ({origin}) matched {r.pointer}" + (" (only one person has it)" if len(owners) <= 1 and not is_text else
                                                              " (several people share it)" if not is_text else " (mentioned in text)")},
                  hops, jumps, act, is_text)

    for e in emails:
        push(1.0, "email", normalise(e), 0, [], False, "email")
    if _digits(phone):
        push(0.9, "phone", phone, 0, [], False, "phone")
    for n in names:
        if _name(n):
            push(0.9, "name", n, 0, [], False, "name")
        else:
            res.stats["too_short"].append("a name with one word is too short to search safely")
    for a in addresses:
        if len(_tokens(a)) >= 3:
            push(0.9, "address", a, 0, [], False, "address")
        else:
            res.stats["too_short"].append("an address with fewer than three words is too short to search safely")
    while heap:
        neg, _, kind, value, jumps, hops, trusted_src, edge = heapq.heappop(heap)
        follow(kind, value, -neg, jumps, hops, trusted_src, edge)

    res.cands = cand
    res.stats["candidates"] = len(cand)
    return res
