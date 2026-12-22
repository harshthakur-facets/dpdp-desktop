"""Compares the data before and after, record by record, against the answer key in cases.json.

The rule it enforces: a record changes only if the answer key says it belongs to the requester (hold, delete) or is a
shared record that mentions them (redact, keep everything else). Every other record must be byte-for-byte identical.
"""

from __future__ import annotations

import json
import re
from datetime import date, timedelta


def key_of(pointer: str):
    """pointer -> (store, collection, id). The part after '#' (a field inside a record) is dropped."""
    store, rest = pointer.split(":", 1)
    coll, rid = rest.split("/", 1)
    rid = rid.split("#")[0]
    if store == "hubspot":
        coll = {"contact": "contacts", "call": "calls", "note": "notes"}[coll]
    return store, coll, rid


def snapshot(connectors) -> dict:
    """Every record in every store, as {(store, collection, id): canonical json text}."""
    snap = {}
    by = {c.name: c for c in connectors}
    for name in ("hubspot", "smartlead", "clickup", "billing"):
        data = json.loads(by[name].state.read_text())
        for coll, recs in data.items():
            if coll.startswith("_") or coll == "lists":   # list memberships are checked by check_lists
                continue
            for r in recs:
                snap[(name, coll, r["id"])] = json.dumps(r, sort_keys=True)
    db = by["praxis"].db
    for coll in db.list_collection_names():
        for d in db[coll].find({}):
            rid = d["session_id"] if coll == "sessions" else d["_id"]
            snap[("praxis", coll, str(rid))] = json.dumps(d, sort_keys=True, default=str)
    return snap


def mention(text: str, needle: str) -> bool:
    """True if `needle` appears as a whole address or number, not inside a longer one (masha.rao@ contains asha.rao@)."""
    if "@" in needle:
        pat = r"(?<![\w.+-])" + re.escape(needle) + r"(?![\w-]|\.\w)"
    else:
        pat = re.escape(needle)
    return re.search(pat, text, flags=re.I) is not None


def digits(s: str) -> str:
    return re.sub(r"\D", "", s)


class Checker:
    def __init__(self):
        self.results: list[tuple[bool, str, str]] = []

    def check(self, ok: bool, name: str, detail: str = ""):
        self.results.append((bool(ok), name, detail))

    @property
    def failed(self):
        return [r for r in self.results if not r[0]]


def check_state(ck: Checker, cases: dict, before: dict, after: dict, conn, as_of: date, label: str):
    """The full comparison at one moment in time."""
    owned_hold, owned_all, shared = {}, set(), {}
    for p in cases["personas"]:
        for ptr, fate in p["owned"].items():
            k = key_of(ptr)
            owned_all.add(k)
            if fate["kind"] == "hold":
                owned_hold[k] = (ptr, fate)
    for ptr, spec in cases["shared"].items():
        shared[key_of(ptr)] = spec
    holds = {h["pointer"]: h for h in conn.execute("SELECT * FROM holds")}

    # 1. owned records
    bad = []
    for k, (ptr, fate) in owned_hold.items():
        due = fate["until"] <= as_of.isoformat()
        h = holds.get(ptr)
        if h is None:
            bad.append(f"{ptr}: no hold recorded")
            continue
        if h["hold_until"] != fate["until"]:
            bad.append(f"{ptr}: held until {h['hold_until']}, answer key says {fate['until']}")
        if h["kept_in"] == "vault":   # moved out of its store at once; the encrypted copy lives until its date
            from app import vault
            if k in after:
                bad.append(f"{ptr}: moved to the vault but still in its store")
            alive = conn.execute("SELECT ciphertext IS NOT NULL FROM vault_copies WHERE id = ?", (h["vault_copy_id"],)).fetchone()
            if due and (h["status"] != "deleted" or (alive and alive[0])):
                bad.append(f"{ptr}: vault copy not destroyed after its date {fate['until']}")
            if not due:
                try:
                    vault.get(conn, h["vault_copy_id"])
                except vault.VaultError as e:
                    bad.append(f"{ptr}: vault copy unreadable ({e})")
                if h["status"] != "held":
                    bad.append(f"{ptr}: hold status {h['status']}")
            continue
        if due:
            if k in after:
                bad.append(f"{ptr}: still exists after its date {fate['until']}")
            if h["status"] != "deleted":
                bad.append(f"{ptr}: timer did not mark it deleted")
        else:
            if k not in after:
                bad.append(f"{ptr}: deleted early (due {fate['until']})")
            elif k[0] != "praxis" and '"restricted": true' not in after[k]:
                bad.append(f"{ptr}: not restricted while held")
            elif k[0] == "praxis" and '"restricted": true' not in after[k]:
                bad.append(f"{ptr}: not restricted while held")
            if h["status"] != "held":
                bad.append(f"{ptr}: hold status {h['status']}")
    ck.check(not bad, f"[{label}] every requester record is held until its exact date, then deleted by the timer",
             "; ".join(bad[:5]) + (f" (+{len(bad) - 5} more)" if len(bad) > 5 else ""))

    # 1b. records deleted at once, with no copy anywhere
    now = [ptr for p in cases["personas"] for ptr, f in p["owned"].items() if f["kind"] == "erase"]
    copied = {r["pointer"] for r in conn.execute("SELECT pointer FROM vault_copies")}
    bad = [ptr for ptr in now if key_of(ptr) in after or ptr in holds or ptr in copied]
    ck.check(now and not bad, f"[{label}] {len(now)} Praxis records are gone at once, with no hold and no vault copy", "; ".join(bad[:5]))

    # 2. records the key says must stay untouched (uncertain matches, requests that were refused)
    bad = [f"{p['key']}:{ptr}" for p in cases["personas"] for ptr, f in p["owned"].items()
           if f["kind"] == "untouched" and (key_of(ptr) not in after or after[key_of(ptr)] != before[key_of(ptr)])]
    ck.check(not bad, f"[{label}] uncertain matches and refused requests were left exactly as they were", "; ".join(bad[:5]))

    # 3. shared records
    bad = []
    for k, spec in shared.items():
        text = after.get(k)
        if text is None:
            bad.append(f"{k}: shared record was deleted")
            continue
        for s in spec["must_keep"]:
            if s.lower() not in text.lower():
                bad.append(f"{k}: lost '{s}'")
        for s in spec["must_lose"]:
            if mention(text, s):
                bad.append(f"{k}: still has '{s}'")
    ck.check(not bad, f"[{label}] shared records lost only the requester's details and kept everyone else's", "; ".join(bad[:5]))

    # 4. everyone else
    expected_change = set(owned_hold) | set(shared) | {key_of(p) for q in cases["personas"] for p in q["owned"]}
    changed = [k for k in before if k not in expected_change and after.get(k) != before[k]]
    ck.check(not changed, f"[{label}] {len(before) - len(expected_change)} other records (everyone else) are byte-for-byte unchanged",
             "; ".join(map(str, changed[:5])))
    new = [k for k in after if k not in before]
    ck.check(not new, f"[{label}] nothing new was created in any store", "; ".join(map(str, new[:5])))


def lists_of(connectors) -> dict:
    """HubSpot list memberships: {list id: (platform, [contact ids])}."""
    hub = next(c for c in connectors if c.name == "hubspot")
    return {l["id"]: (l.get("platform"), list(l["contact_ids"])) for l in json.loads(hub.state.read_text()).get("lists", [])}


def check_lists(ck: Checker, cases: dict, before: dict, after: dict, approved: dict):
    """Erased people leave every list (their contact is gone from HubSpot, moved to the vault); nobody else moves."""
    gone = {key_of(ptr)[2] for p in cases["personas"] if p["key"] in approved
            for ptr, f in p["owned"].items() if f["kind"] == "hold" and ptr.startswith("hubspot:contact/")}
    bad = []
    for lid, (platform, members) in before.items():
        expect = [m for m in members if m not in gone]
        if after.get(lid, (None, None))[1] != expect:
            bad.append(f"{lid}: expected {len(expect)} members, got {len(after.get(lid, (None, []))[1] or [])}")
    removed = sum(len(m) for _, m in before.values()) - sum(len(m) for _, m in after.values())
    ck.check(not bad and removed > 0, f"HubSpot ad-sync lists: {removed} requester membership(s) removed, every other membership "
             "unchanged", "; ".join(bad[:5]))


def check_no_trace(ck: Checker, cases: dict, after: dict, approved: dict, label: str):
    """After erasure, a requester's address/phone may appear only inside records deliberately kept for them."""
    held = {key_of(ptr) for p in cases["personas"] for ptr, f in p["owned"].items() if f["kind"] == "hold"}
    leaks = []
    for p in cases["personas"]:
        if p["key"] not in approved:
            continue
        needles = [approved[p["key"]]["email"]] + ([p["alias"]["value"]] if p.get("alias") else [])
        if p.get("phone"):
            needles.append(p["phone"])
        for k, text in after.items():
            if k in held:
                continue
            hay = text
            for n in needles:
                if mention(hay, n) or (n.startswith("+") and digits(n)[-10:] in digits(hay)):
                    # a different person's contact that only SHARES the phone (front desk) is a deliberate leave-alone
                    owner_untouched = any(key_of(ptr) == k and f["kind"] == "untouched"
                                          for q in cases["personas"] for ptr, f in q["owned"].items())
                    if not owner_untouched:
                        leaks.append(f"{p['key']}: {n} in {k}")
    ck.check(not leaks, f"[{label}] no requester address or phone is left outside the held records", "; ".join(leaks[:5]))


def check_minimal(ck: Checker, cases: dict, after: dict, label: str, conn=None):
    """With ERASURE_DESK_HELD_COPY=minimal, a held personal-data copy keeps only its whitelisted fields and holds no email at all;
    invoices and log rows are kept whole."""
    import re
    from app import minimise
    bad, kept_whole = [], []
    for p in cases["personas"]:
        for ptr, f in p["owned"].items():
            if f["kind"] != "hold":
                continue
            k = key_of(ptr)
            import json as _j
            h = conn.execute("SELECT * FROM holds WHERE pointer = ? AND status = 'held'", (ptr,)).fetchone() if conn else None
            if h is not None and h["kept_in"] == "vault":   # the kept copy is in the vault, not in the store
                from app import vault
                rec = vault.get(conn, h["vault_copy_id"])["record"]
                text = _j.dumps(rec)
            elif k in after:
                rec, text = _j.loads(after[k]), after[k]
            else:
                continue
            if f["class"] == "personal_data":
                extra = set(rec) - minimise.allowed_keys(k[0], k[1])
                if extra:
                    bad.append(f"{ptr}: kept {sorted(extra)}")
                if re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text):
                    bad.append(f"{ptr}: still holds an email")
            else:
                kept_whole.append(ptr)
    ck.check(not bad, f"[{label}] minimal held copies keep only evidence fields and no email", "; ".join(bad[:5]))
    ck.check(kept_whole, f"[{label}] invoices and log rows were left whole ({len(kept_whole)} records)")
