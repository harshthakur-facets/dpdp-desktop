"""Runs every connector for one request and saves what they found."""

from __future__ import annotations

import json
from dataclasses import asdict

from app import db, retention_policy
from app import jump
from app.connectors import ALL_CONNECTORS
from app.connectors.base import Finding, fingerprint


def discover_all(connector, req) -> list:
    """Searches one store for the requester's email AND every confirmed alias. One finding per record: if two
    identifiers hit the same record, the surer match wins."""
    found: dict = {}
    for ident in db.identifiers(req):
        for f in connector.discover(ident, req["phone"]):
            old = found.get(f.pointer)
            if old is None or (old.confidence == "low" and f.confidence == "high"):
                found[f.pointer] = f
    return list(found.values())


def find_all(connectors, req):
    """Everything found for one request, by two routes that are merged.
    1. The direct search: each store looks for the email and every confirmed alias (the original, exact route).
    2. The jumping search (app/jump.py): starts from every identifier given, hops across records, tags each record with
       the chain of hops and a score. Records found only this way are 'possible' (unticked) unless every hop was strong.
    Returns (findings, stats). The same function builds the plan a person sees AND the fresh plan re-checked just before
    anything is changed, so the two can only differ if the data changed."""
    found: dict = {}
    gaps: list = []
    notes: list = []
    for c in connectors:
        if hasattr(c, "search_gaps"):
            c.search_gaps = []
        if hasattr(c, "search_notes"):
            c.search_notes = []
        for f in discover_all(c, req):
            f.score = 1.0 if f.confidence == "high" else 0.6
            f.hops = [{"via": f.matched_on, "score": f.score, "text": f"request {f.matched_on} matched {f.pointer}"}]
            found[f.pointer] = f
        gaps += [g for g in getattr(c, "search_gaps", []) if g not in gaps]
        notes += [n for n in getattr(c, "search_notes", []) if n not in notes]
    sd = db.seeds(req)
    res = jump.run(list(connectors), db.identifiers(req), req["phone"] or "", sd["names"], sd["addresses"])
    for ptr, cd in res.cands.items():
        if ptr in found:
            if cd.score > found[ptr].score and found[ptr].confidence == "low" and cd.score >= jump.HIGH:
                found[ptr].confidence = "high"
            if cd.score > found[ptr].score:
                found[ptr].score, found[ptr].hops = cd.score, cd.hops
            continue
        r = cd.rec
        found[ptr] = Finding(store=r.store, record_type=r.record_type, pointer=ptr, matched_on=cd.hops[-1]["via"],
                             value_hash=fingerprint(db.identifiers(req)[0]), retention_class=r.retention_class,
                             summary=r.summary + " (found by jumping from another identifier)", action=cd.action,
                             confidence="high" if cd.score >= jump.HIGH else "low", record_date=r.record_date,
                             hops=cd.hops, score=round(cd.score, 2))
    # A phone that sits on many different people must not tag any of them, even through the direct search.
    for ptr in [p for p, f in found.items() if f.matched_on == "phone" and f.hops and f.hops[0]["via"] == "phone"
                and _digits_in(req["phone"]) in res.common_phones]:
        del found[ptr]
    res.stats["common_phones"] = sorted(res.common_phones)
    if notes:   # what the search cannot see by design (e.g. HubSpot's recycling bin): shown on the plan, no acknowledgement
        res.stats["notes"] = list(notes)
    if gaps:   # parts of a store that could not be read: the plan must say so, never look complete
        res.stats["unsearched"] = "; ".join(gaps)
    return list(found.values()), res.stats


def _digits_in(p):
    import re
    d = re.sub(r"\D", "", p or "")
    return d[-10:] if len(d) >= 10 else ""


def _extend_parents(conn, rid: int, connectors) -> int:
    """Where two periods apply the longest wins. A billing contact record is the key to its invoices, so it is held at
    least as long as the longest invoice kept under it (otherwise invoices would outlive the identity they belong to)."""
    recs = {}
    for c in connectors:
        for r in c.iter_records():
            recs[r.pointer] = r
    own = {r.own_id: r for r in recs.values() if r.own_id}
    items = {i["pointer"]: i for i in conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,))}
    changed = 0
    for ptr, it in items.items():
        rec = recs.get(ptr)
        if rec is None or it["retention_class"] not in ("billing", "tax") or not it["hold_until"]:
            continue
        for link in rec.links:
            parent = own.get(link)
            pit = items.get(parent.pointer) if parent else None
            if pit and pit["action"] == "hold" and pit["hold_until"] and pit["hold_until"] < it["hold_until"]:
                conn.execute("UPDATE manifest_items SET hold_until = ? WHERE id = ?", (it["hold_until"], pit["id"]))
                items[parent.pointer] = {**dict(pit), "hold_until": it["hold_until"]}
                changed += 1
    if changed:
        db.audit(conn, rid, "system", "parent_hold_extended", {"records": changed})
    return changed


def run_discovery(conn, request_id: int, actor: str, connectors=None) -> int:
    req = db.get_request(conn, request_id)
    if req is None:
        raise ValueError(f"no request {request_id}")
    connectors = connectors if connectors is not None else ALL_CONNECTORS

    # Re-running discovery replaces the old manifest (the audit log keeps history).
    conn.execute("DELETE FROM manifest_items WHERE request_id = ?", (request_id,))
    total = 0
    all_findings, stats = find_all(connectors, req)
    by_store: dict = {}
    for f in all_findings:
        by_store.setdefault(f.store, []).append(f)
    for c in connectors:
        assert c.read_only, f"{c.name} is not read-only; discovery only runs read-only connectors"
        findings = by_store.get(c.name, [])
        for f in findings:
            row = asdict(f)
            hold_until = None
            row["action"] = retention_policy.planned_action(row["action"], row["retention_class"])
            if req["request_type"] == "access":
                row["action"] = "show"   # an access request only SHOWS the person what is held: nothing is held, changed or deleted
            if row["action"] == "hold":
                # Rule 8(3): the plan is to HOLD this record (restricted) until its period ends, not delete it now.
                hold_until = retention_policy.hold_until(row["retention_class"], row["record_date"])
            conn.execute(
                "INSERT INTO manifest_items (request_id, store, record_type, pointer, matched_on, "
                "value_hash, retention_class, summary, action, confidence, record_date, include_item, hold_until, hops, score) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (request_id, row["store"], row["record_type"], row["pointer"], row["matched_on"],
                 row["value_hash"], row["retention_class"], row["summary"], row["action"],
                 row["confidence"], row["record_date"], 0 if row["confidence"] == "low" else 1, hold_until,
                 json.dumps(row["hops"]), row["score"]),
            )
        db.audit(conn, request_id, actor, "discovery_ran", {"store": c.name, "found": len(findings)})
        total += len(findings)
    _extend_parents(conn, request_id, connectors)
    if stats.get("unsearched"):
        db.audit(conn, request_id, actor, "search_incomplete", {"not_searched": stats["unsearched"]})
        db.flag(conn, request_id, "the search is incomplete: " + stats["unsearched"])
    elif (req["needs_attention"] or "").startswith("the search is incomplete"):
        # a clean re-search: the old banner no longer applies
        conn.execute("UPDATE requests SET needs_attention = NULL WHERE id = ?", (request_id,))
        db.audit(conn, request_id, actor, "search_incomplete_cleared", {"note": "the re-search covered every part it needs"})
    db.audit(conn, request_id, actor, "jump_ran", {k: (v if not isinstance(v, list) or k == "notes" else len(v)) for k, v in stats.items()})
    if req["status"] in ("received", "verified", "discovered"):
        db.set_status(conn, request_id, "discovered")
    conn.commit()
    return total
