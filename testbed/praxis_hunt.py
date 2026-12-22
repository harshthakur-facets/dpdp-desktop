"""Search (and optionally erase) the fake people in the local Praxis test database, with the REAL-mode connector.

    python -m testbed.praxis_hunt          # search with the read-only login, scored against the answer key
    python -m testbed.praxis_hunt --act    # also run the desk's full approve + erase for asha, then check what is left

Only ever connects to the local test database (see testbed/praxis_local.py). --act resets the fake data first and after.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

from testbed import praxis_local as pl

bad: list = []


def check(ok, text: str) -> None:
    print(("  ok    " if ok else "  WRONG ") + text)
    if not ok:
        bad.append(text)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--act", action="store_true")
    a = ap.parse_args()
    for k in ("PRAXIS_MONGO_URI", "ERASURE_DESK_ALLOW_REAL_ERASE"):
        os.environ.pop(k, None)     # this process must never pick up a real database from the terminal
    tmp = tempfile.mkdtemp(prefix="praxis-hunt-")
    os.environ["ERASURE_DESK_DB"] = str(Path(tmp) / "hunt.db")
    os.environ["ERASURE_DESK_PSEUDO_KEY"] = "local-test-key"
    os.environ.pop("ERASURE_DESK_APPROVERS", None)
    from pymongo.errors import OperationFailure
    from app import db, erasure, holds, matching
    from app.connectors.praxis_mongo import PraxisMongoConnector, pseudonym
    from app.discovery import find_all, run_discovery

    docs, _ = pl.build()
    pl.reset()
    key_of = {pl.pointer(f"{c}/{k}", docs): f"{c}/{k}" for c in docs for k in docs[c]}
    ro = PraxisMongoConnector(client=pl.client("reader"), db_name=pl.DB_NAME)

    print("\nRead-only login")
    try:
        ro.db["users"].update_one({}, {"$set": {"x": 1}})
        check(False, "the read-only login must not be able to write")
    except OperationFailure:
        check(True, "MongoDB refuses writes from it")

    conn = db.connect()
    n = {c: ro.db[c].count_documents({"noise": True}) for c in ("sessions", "cli_gateway_audit")}
    print(f"\nNoise in the database: {n}")
    for t in ("asha", "vikram"):   # how many noise records quote the address in their text: the search must not claim them
        rx = matching.email_pattern(pl.CASES[t]["email"])
        print(f"  info  noise records that mention {t}'s exact address:",
              ro.db["sessions"].count_documents({"noise": True, "sdk_session_jsonl": rx})
              + ro.db["cli_gateway_audit"].count_documents({"noise": True, "args.input": rx}))
    for name, case in pl.CASES.items():
        rid = db.create_request(conn, case["email"], None, "test", "erasure", "tester")
        req = db.get_request(conn, rid)
        t0 = time.time()
        got = {key_of.get(f.pointer, f.pointer): f for f in find_all([ro], req)[0]}
        secs = time.time() - t0
        direct = {key_of.get(f.pointer, f.pointer) for f in ro.discover(case["email"])}
        print(f"\nSearch: {name} ({case['why']}): {len(got)} found in {secs:.1f}s")
        check(not [k for k in case["must_find"] if k not in got], f"missed: {[k for k in case['must_find'] if k not in got]}")
        check(not [k for k in case["must_find"] if k not in direct], f"missed by the direct search alone: {[k for k in case['must_find'] if k not in direct]}")
        check(not [k for k in case["must_not"] if k in got], f"wrongly listed: {[k for k in case['must_not'] if k in got]}")
        check(all(k in got and got[k].confidence == "low" for k in case["low_only"]), f"possible matches shown unticked: {case['low_only']}")
        extra = set(got) - set(case["must_find"]) - set(case["low_only"]) - set(case["known_gap"])
        check(not extra, f"false hits, noise included: {len(extra)}")
        print(f"  info  known gaps not listed: {[k for k in case['known_gap'] if k not in got]}")
    if a.act:
        act(conn, db, erasure, holds, matching, run_discovery, PraxisMongoConnector, pseudonym, docs, key_of)
        pl.reset()
    print(f"\n{'ALL OK' if not bad else str(len(bad)) + ' PROBLEM(S)'}")
    return 1 if bad else 0


def act(conn, db, erasure, holds, matching, run_discovery, Connector, pseudonym, docs, key_of) -> None:
    from datetime import date
    from bson import ObjectId
    rw = Connector(client=pl.client("eraser"), db_name=pl.DB_NAME)
    case = pl.CASES["asha"]
    email, shared = case["email"], "sessions/dina_as_asha"
    own = [k for k in case["must_find"] if k != shared]
    noise0 = noise_print(rw.db)

    def doc(key):
        coll, k = key.split("/")
        return rw.db[coll].find_one({"_id": docs[coll][k]["_id"]})

    def blob(k):
        return rw.db["artifact_fs.files"].find_one({"_id": ObjectId(docs["artifacts"][k]["content_ref"])})

    def everything():
        return {c: sorted(map(repr, rw.db[c].find({"noise": {"$ne": True}}))) for c in [*docs, "artifact_fs.files", "artifact_fs.chunks"]}

    def plan():
        rid = db.create_request(conn, email, None, "test", "erasure", "tester")
        erasure.verify_identity(conn, rid, "tester", "invented person")
        run_discovery(conn, rid, "tester", [rw])
        return rid

    def approve(rid):
        ids = [i["id"] for i in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]
        erasure.approve(conn, rid, "approver", "tester", email, ids, len(ids), reason="invented person in the local test database",
                        ack_gaps=True)

    def erase(rid):
        try:
            print("  info  results:", erasure.erase(conn, rid, "tester", [rw]))
            return ""
        except erasure.StepError as e:
            return str(e)

    print("\nErase: asha, through the desk")
    check(not rw.can_erase, "blocked while ERASURE_DESK_ALLOW_REAL_ERASE is not set")
    os.environ["ERASURE_DESK_ALLOW_REAL_ERASE"] = "1"
    try:
        print(" A session edited after the plan")
        rid = plan()
        approve(rid)
        rw.db["sessions"].update_one({"session_id": "test-asha_1"}, {"$push": {"history": {"role": "user", "content": "one more thing"}}})
        before = everything()
        check("edited after the plan" in erase(rid), "the erase stops")
        check(everything() == before, "nothing in Praxis changed")
        check(db.get_request(conn, rid)["status"] == "discovered", "the request is back in review")

        print(" A file that cannot be deleted")
        pl.reset()
        untouched = case["must_not"] + case["low_only"] + case["known_gap"]
        others = {k: doc(k) for k in untouched}
        rid = plan()
        approve(rid)
        real, target = rw._delete_gridfs, docs["artifacts"]["asha_report"]["content_ref"]

        def broken(bucket, ref):
            if str(ref) == target:
                raise RuntimeError("simulated")
            real(bucket, ref)
        rw._delete_gridfs = broken
        why = erase(rid)
        rw._delete_gridfs = real
        check("failed" in why and db.get_request(conn, rid)["status"] == "approved", "the erase says so and the request is not closed")
        check(doc("artifacts/asha_report") and blob("asha_report") and doc("sessions/asha_1"), "the file and its session are still there to be found")

        print(" Run again")
        t0 = time.time()
        check(erase(rid) == "", "the erase finishes")
        print(f"  info  took {time.time() - t0:.1f}s")
        check(db.get_request(conn, rid)["status"] == "erased", "the request ends as erased")
        audit = [k for k in own if k.startswith("cli_gateway_audit/")]
        mentions = ["raptor_command_log/dina_mentions_asha", "tool_executions/mentions_asha"]
        logs = [k for k in own if k.startswith(("raptor_command_log/", "repository_access_logs/")) and k not in mentions]
        personal = [k for k in own if k not in audit + logs + mentions]
        left = [k for k in personal if doc(k)]
        check(not left, f"{len(personal)} personal records deleted at once, left: {left}")
        check(not blob("asha_report") and not blob("asha_csv"), "her stored files are gone from GridFS")
        check(not conn.execute("SELECT 1 FROM vault_copies").fetchone(), "no copy went into the vault")
        rows = {h["pointer"] for h in conn.execute("SELECT pointer FROM holds WHERE request_id = ?", (rid,))}
        check({key_of[p] for p in rows} == set(audit + logs), f"only the {len(audit)} audit rows and {len(logs)} other log rows are held")
        for k in logs:
            row = doc(k) or {}
            check(row.get("restricted") and not matching.record_mentions({x: str(v) for x, v in row.items()}, email),
                  f"{k}: held, without the address")
        for k in mentions:
            row = doc(k)
            check(row and not row.get("restricted") and not matching.record_mentions({x: str(v) for x, v in row.items()}, email),
                  f"{k}: stays, with the address taken out")
        for k in audit:
            row = doc(k)
            check(row["user_email"] == pseudonym(email) and row["restricted"] and not matching.record_mentions({x: str(v) for x, v in row.items()}, email),
                  f"{k}: held, email replaced by the keyed hash, in the arguments too")

        s = doc(shared) or {}
        check(s.get("user_info", {}).get("email") == "dina.shah@example.com" and not matching.record_mentions({k: str(v) for k, v in s.items()}, email),
              "Dina's session that ran on Asha's behalf stays, with Asha's address taken out")
        check(blob("dina_notes") and blob("dina_shared_file"), "Dina's stored files are untouched")
        moved = [k for k in untouched if doc(k) != others[k]]
        check(not moved, f"other people's records changed: {moved}")
        check(noise_print(rw.db) == noise0, "the noise is unchanged, record by record")

        print(" The hold timer, run as if every date had passed")
        print("  info ", holds.run_due(conn, [rw], today=date(2099, 1, 1)))
        check(not [k for k in audit + logs if doc(k)], "the held log rows are gone")
        check(doc(shared) is not None and blob("dina_shared_file") and noise_print(rw.db) == noise0, "Dina's records and the noise are still there")
    finally:
        os.environ.pop("ERASURE_DESK_ALLOW_REAL_ERASE", None)


def noise_print(d) -> str:
    """One fingerprint over every noise record."""
    import hashlib
    from bson import encode
    h = hashlib.sha256()
    for coll in ("sessions", "cli_gateway_audit"):
        for r in d[coll].find({"noise": True}).sort("_id", 1):
            h.update(encode(r))
    return h.hexdigest()


if __name__ == "__main__":
    sys.exit(main())
