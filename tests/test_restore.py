from app import db, restore
from app.connectors import ALL_CONNECTORS
from tests.conftest import approve, discovered


def test_restored_backup_brings_erased_person_back_into_review(client):
    rid = discovered(client)
    approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    assert restore.find_restored(conn) == {}                    # held records are restricted: nothing active
    for c in ALL_CONNECTORS:                                    # restore the backup: everything is active again
        c.reset()
    assert "asha.rao@example.com" in restore.find_restored(conn)
    out = restore.replay(conn)
    new = db.get_request(conn, out["requests"][0])
    assert new["status"] == "discovered" and "backup restore" in new["needs_attention"] and new["approved_hash"] is None
    assert restore.replay(conn)["requests"] == []               # not opened twice while one is waiting
    assert "dina.shah@example.com" not in {r["email"] for r in conn.execute("SELECT email FROM requests")}


def test_tuning_summary_counts_only(client):
    from app import tuning
    discovered(client)
    s = tuning.summary(db.connect())
    assert s["requests"] == 1 and "settings_now" in s and "@" not in str(s["possible_records_by_hops"])
