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
    assert results.count("held") == 15 and "failed" not in results and "manual_task" not in results
    # Rule 8(3): Asha's two sessions are kept, restricted and out of active use; Dina's session is not touched.
    assert praxis.db["sessions"].count_documents({"user_info.email": "asha.rao@example.com", "restricted": True}) == 2
    assert praxis.db["sessions"].count_documents({"restricted": True}) == 2
    assert praxis.db["agent_memories"].count_documents({"restricted": True}) == 1
    assert praxis.db["agent_memories"].count_documents({}) == 2  # org-wide memory untouched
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
