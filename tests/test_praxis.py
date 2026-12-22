from app import db
from app.connectors import ALL_CONNECTORS
from app.connectors.praxis_mongo import PraxisMongoConnector, pseudonym
from tests.conftest import approve, discovered


def test_praxis_discovery_finds_every_collection():
    c = PraxisMongoConnector()
    ptrs = {f.pointer for f in c.discover("Asha.Rao@example.com")}
    assert ptrs == {
        "praxis:sessions/s-100", "praxis:sessions/s-101", "praxis:artifacts/art-1",
        "praxis:users/u1", "praxis:organization_memberships/m1", "praxis:agent_memories/mem-1",
        "praxis:session_feedback/fb-1", "praxis:cli_gateway_audit/aud-1",
    }
    assert not any("s-200" in p or "u2" in p or "mem-2" in p for p in ptrs)  # other people and org-wide rows


def test_audit_rows_are_held_with_record_date():
    c = PraxisMongoConnector()
    audit = next(f for f in c.discover("asha.rao@example.com") if f.record_type == "audit_row")
    assert audit.retention_class == "processing_log" and audit.record_date.startswith("2026-06-01")
    assert c.lock(audit.pointer, "asha.rao@example.com", "2027-06-01") == "held"
    row = c.db["cli_gateway_audit"].find_one({"_id": "aud-1"})
    assert row["user_email"] == pseudonym("asha.rao@example.com") and row["restricted"] and row["keep_until"] == "2027-06-01"
    assert "asha" not in str(row)


def test_end_to_end_erases_hubspot_and_praxis(client):
    praxis = next(c for c in ALL_CONNECTORS if c.name == "praxis")
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    assert db.get_request(conn, rid)["status"] == "erased"
    results = [r["result"] for r in conn.execute("SELECT result FROM manifest_items")]
    assert results.count("held") + results.count("vaulted") == 8 and results.count("deleted") == 7 and "failed" not in results and "manual_task" not in results
    # Asha's Praxis data is deleted at once, with no hold and no vault copy; Dina's session and the org memory stay.
    assert [s["session_id"] for s in praxis.db["sessions"].find({})] == ["s-200"]
    assert [m["_id"] for m in praxis.db["agent_memories"].find({})] == ["mem-2"]
    assert [a["_id"] for a in praxis.db["artifacts"].find({})] == ["art-2"]
    assert not conn.execute("SELECT 1 FROM vault_copies WHERE pointer LIKE 'praxis:%'").fetchone()
    assert [h["pointer"] for h in conn.execute("SELECT pointer FROM holds WHERE pointer LIKE 'praxis:%'")] == ["praxis:cli_gateway_audit/aud-1"]
    assert praxis.discover("asha.rao@example.com") == []
    hold = conn.execute("SELECT * FROM holds WHERE retention_class = 'processing_log'").fetchone()
    assert (hold["retention_class"], hold["hold_until"], hold["status"]) == ("processing_log", "2027-06-01", "held")


def test_real_mode_refuses_erase_by_default():
    import mongomock
    c = PraxisMongoConnector(client=mongomock.MongoClient())  # injected client = "real" mode
    assert c.can_erase is False
    for call in (lambda: c.erase("praxis:users/u1", "delete", "a@example.com", None),
                 lambda: c.lock("praxis:cli_gateway_audit/aud-1", "a@example.com", "2027-01-01")):
        try:
            call()
            assert False
        except PermissionError:
            pass


def test_audit_row_arguments_lose_the_email_too():
    c = PraxisMongoConnector()
    c.db["cli_gateway_audit"].update_one({"_id": "aud-1"}, {"$set": {"args": {"to": ["Asha.Rao@example.com"], "cc": "masha.rao@example.com"}}})
    c.lock("praxis:cli_gateway_audit/aud-1", "asha.rao@example.com", "2027-06-01")
    row = c.db["cli_gateway_audit"].find_one({"_id": "aud-1"})
    assert row["args"] == {"to": [pseudonym("asha.rao@example.com")], "cc": "masha.rao@example.com"}


def test_real_field_names_and_mixed_case_addresses():
    from datetime import datetime
    c = PraxisMongoConnector()
    c.db["sessions"].insert_one({"session_id": "s-up", "user_info": {"email": "Asha.Rao@Example.com"}, "updated_at": datetime(2026, 3, 1)})
    c.db["session_feedback"].insert_one({"_id": "fb-up", "user_id": "ASHA.RAO@example.com", "timestamp": datetime(2026, 4, 1)})
    dates = {f.pointer: f.record_date for f in c.discover("asha.rao@example.com")}
    assert dates["praxis:sessions/s-up"].startswith("2026-03-01") and dates["praxis:session_feedback/fb-up"].startswith("2026-04-01")


def test_a_session_run_for_someone_else_stays_and_only_loses_their_address(client):
    praxis = next(c for c in ALL_CONNECTORS if c.name == "praxis")
    praxis.db["sessions"].update_one({"session_id": "s-200"}, {"$set": {"a2a_acting_user_email": "asha.rao@example.com"}})
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    assert db.get_request(db.connect(), rid)["status"] == "erased"
    s = praxis.db["sessions"].find_one({"session_id": "s-200"})
    assert s["user_info"]["email"] == "dina.shah@example.com" and s["a2a_acting_user_email"] == "[redacted]"
    assert praxis.db["artifacts"].find_one({"_id": "art-2"})      # its files are Dina's


def test_a_file_that_cannot_be_deleted_keeps_its_session_findable(client, monkeypatch):
    praxis = next(c for c in ALL_CONNECTORS if c.name == "praxis")
    rid = discovered(client)
    approve(client, rid)
    with monkeypatch.context() as m:
        m.setattr(praxis, "_delete_gridfs", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
        client.post(f"/requests/{rid}/erase")
    assert db.get_request(db.connect(), rid)["status"] == "approved"
    assert praxis.db["artifacts"].find_one({"_id": "art-1"}) and praxis.db["sessions"].find_one({"session_id": "s-100"})
    client.post(f"/requests/{rid}/erase")
    assert db.get_request(db.connect(), rid)["status"] == "erased"
    assert not praxis.db["artifacts"].find_one({"_id": "art-1"}) and not praxis.db["sessions"].find_one({"session_id": "s-100"})
