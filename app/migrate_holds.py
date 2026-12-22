"""One-off: move records that are held IN their store into the desk's encrypted vault.

Before the vault, a held record stayed where it was (a HubSpot contact tagged "held", its notes left as they were). This
copies each such record into the vault, checks the copy (decrypts, checksum matches), and only then deletes the record
from its store. The hold keeps its date, its freeze and its request. A record whose copy fails is left exactly as it is.

    python -m app.migrate_holds            # dry run: lists what would move, changes nothing
    python -m app.migrate_holds --apply    # moves them

Records a store cannot give up (a record shared with another person, a store with no snapshot) stay held in place and are
listed as such. Run it with the same environment as the desk (database, HubSpot switches, vault key).
"""

from __future__ import annotations

import argparse

from app import db, minimise, vault
from app.connectors import ALL_CONNECTORS
from app.connectors.base import fingerprint

ACTOR = "migrate-holds"


def run(conn, connectors=None, apply: bool = False) -> dict:
    connectors = {c.name: c for c in (connectors if connectors is not None else ALL_CONNECTORS)}
    rows = conn.execute("SELECT * FROM holds WHERE status = 'held' AND COALESCE(kept_in, 'store') != 'vault' "
                        "ORDER BY request_id, CASE WHEN pointer LIKE '%:contact/%' THEN 1 ELSE 0 END, id").fetchall()
    out = {"would_move" if not apply else "moved": [], "stay_in_place": [], "failed": []}
    key = "would_move" if not apply else "moved"
    # Copy everything first (a contact's copy then still carries its linked activities), then delete.
    snaps = {}
    for h in rows:
        c = connectors.get(h["store"])
        if not vault.can_move(c, h["pointer"]):
            out["stay_in_place"].append(h["pointer"])
            continue
        try:
            snap = vault.snapshot_of(c, h["pointer"])
        except Exception as e:
            out["failed"].append((h["pointer"], f"could not read it ({type(e).__name__})"))
            continue
        if snap is None:
            out["failed"].append((h["pointer"], "not found in the store"))
            continue
        snaps[h["id"]] = (h, c, snap)
    if not apply:
        out[key] = [h["pointer"] for h, _, _ in snaps.values()]
        return out
    for hid, (h, c, snap) in snaps.items():
        req = db.get_request(conn, h["request_id"])
        snap.update({"request_id": h["request_id"], "approved_by": req["approved_by"] if req else None,
                     "identity_hash": fingerprint(req["email"]) if req else None, "hold_until": h["hold_until"],
                     "retention_class": h["retention_class"], "copied_at": db.now(), "migrated": True})
        try:
            cid = vault.put(conn, h["request_id"], h["store"], h["pointer"], snap, minimise.mode())
        except vault.VaultError as e:
            out["failed"].append((h["pointer"], str(e)))
            db.audit(conn, h["request_id"], ACTOR, "vault_copy_failed", {"pointer": h["pointer"], "why": str(e)[:200]})
            conn.commit()
            continue
        try:
            gone = c.erase(h["pointer"], "delete", req["email"] if req else "", None)
        except Exception as e:
            out["failed"].append((h["pointer"], f"copied to the vault, but not removed from the store ({type(e).__name__})"))
            db.audit(conn, h["request_id"], ACTOR, "item_failed", {"pointer": h["pointer"], "error": type(e).__name__,
                                                                  "note": "copied to the vault, but not removed from the store"})
            conn.execute("UPDATE holds SET vault_copy_id = ? WHERE id = ?", (cid, hid))   # still held in place
            conn.commit()
            continue
        conn.execute("UPDATE holds SET kept_in = 'vault', vault_copy_id = ?, restricted = 1 WHERE id = ?", (cid, hid))
        db.audit(conn, h["request_id"], ACTOR, "hold_migrated_to_vault", {"pointer": h["pointer"], "copy": cid,
                                                                         "store_result": gone, "until": h["hold_until"]})
        conn.commit()
        out[key].append(h["pointer"])
    for c in connectors.values():
        if hasattr(c, "take_followups"):
            c.take_followups()   # nothing to opt out of: the contact itself is gone
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Move held-in-place records into the encrypted vault.")
    ap.add_argument("--apply", action="store_true", help="move them (default: dry run, changes nothing)")
    args = ap.parse_args()
    with db.connect() as conn:
        out = run(conn, apply=args.apply)
    label = "Moved" if args.apply else "Would move (dry run, nothing changed)"
    moved = out.get("moved", out.get("would_move", []))
    print(f"{label}: {len(moved)}")
    for p in moved:
        print("  ", p)
    if out["stay_in_place"]:
        print(f"Stay held in place (the store cannot give them up): {len(out['stay_in_place'])}")
        for p in out["stay_in_place"]:
            print("  ", p)
    if out["failed"]:
        print(f"Not moved, left as they are: {len(out['failed'])}")
        for p, why in out["failed"]:
            print("  ", p, "-", why)
    if not args.apply and moved:
        print("Run again with --apply to move them.")


if __name__ == "__main__":
    main()
