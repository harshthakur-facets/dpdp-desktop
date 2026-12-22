"""The dangerous cases. Erasing cannot be undone, so each of these must end with nothing wrong deleted."""

from datetime import date

import pytest

from app import db, holds
from app.connectors import ALL_CONNECTORS
from app.connectors.hubspot_mock import HubSpotMockConnector
from tests.conftest import approve, discovered

HUB = ALL_CONNECTORS[0]


def status(rid):
    return db.get_request(db.connect(), int(rid))["status"]


def test_approval_needs_the_exact_email_and_count(client):
    rid = discovered(client)
    assert "error=" in approve(client, rid, email="asha.rao@example.org")      # wrong email
    assert "error=" in approve(client, rid, count=3)                           # wrong count
    assert "error=" in approve(client, rid, ids=[])                            # nothing ticked
    assert "error=" in approve(client, rid, approver="mailbox-bot")            # a bot cannot approve
    assert "error=" in approve(client, rid, approver="")
    assert status(rid) == "discovered"
    assert len(HUB.discover("asha.rao@example.com")) == 4                      # nothing touched


def test_approvers_list_is_enforced(client, monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_APPROVERS", "priya, ravi")
    rid = discovered(client)
    assert "error=" in approve(client, rid, approver="sam")
    assert "error=" not in approve(client, rid, approver="Ravi")


def test_erase_is_refused_before_approval(client):
    rid = discovered(client)
    client.post(f"/requests/{rid}/erase")
    assert status(rid) == "discovered" and len(HUB.discover("asha.rao@example.com")) == 4


def test_unticked_records_are_never_touched(client):
    rid = discovered(client)
    conn = db.connect()
    n2 = conn.execute("SELECT id FROM manifest_items WHERE pointer = 'hubspot:note/n2'").fetchone()["id"]
    ids = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE include_item = 1") if r["id"] != n2]
    approve(client, rid, ids=ids)
    client.post(f"/requests/{rid}/erase")
    assert status(rid) == "erased"
    body = next(n for n in HUB._load()["notes"] if n["id"] == "n2")["body"]
    assert "asha.rao@example.com" in body                                         # left exactly as it was
    results = {r["pointer"]: r["result"] for r in db.connect().execute("SELECT * FROM manifest_items")}
    assert results["hubspot:note/n2"] == "skipped_by_reviewer"


def test_low_confidence_match_needs_a_reason_even_though_it_starts_ticked(client, monkeypatch):
    monkeypatch.setattr("app.erasure.MIN_REASON", 15)   # the written note switched on
    rid = discovered(client, email="someone.else@example.com")
    conn = db.connect()
    conn.execute("UPDATE requests SET phone = '+1 415 555 0103' WHERE id = ?", (rid,))
    conn.commit()
    client.post(f"/requests/{rid}/discover")
    rows = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    assert rows and all(r["confidence"] == "low" and r["include_item"] == 1 for r in rows)
    assert "error=" in approve(client, rid, ids=[r["id"] for r in rows])         # weak matches: refused without a reason
    assert len(HUB.discover("chen.li@example.net")) == 2                          # Chen's data intact


def test_plan_changed_since_approval_aborts_before_touching_anything(client):
    rid = discovered(client)
    approve(client, rid)
    data = HUB._load()                                                            # a new record appears
    data["notes"].append({"id": "n9", "contact_id": "101", "company": "Acme Cloud", "body": "new note"})
    HUB._save(data)
    client.post(f"/requests/{rid}/erase")
    assert status(rid) == "discovered"                                            # sent back to review
    assert len(HUB.discover("asha.rao@example.com")) == 5                         # nothing was deleted
    events = [e["action"] for e in db.connect().execute("SELECT action FROM audit_events WHERE request_id = ?", (rid,))]
    assert "erase_aborted" in events and "erase_ran" not in events


def test_tampering_with_the_plan_after_approval_is_caught(client):
    rid = discovered(client)
    approve(client, rid)
    conn = db.connect()
    conn.execute("UPDATE manifest_items SET action = 'delete' WHERE pointer LIKE 'praxis:cli_gateway_audit/%'")
    conn.commit()
    client.post(f"/requests/{rid}/erase")
    assert status(rid) == "approved" and len(HUB.discover("asha.rao@example.com")) == 4


def test_someone_elses_record_that_contains_the_email_is_never_deleted(client):
    """Dina's contact record mentions Asha's email in a field no search looks at. The wide scan must catch it,
    refuse to close, and leave Dina's record alone."""
    data = HUB._load()
    next(c for c in data["contacts"] if c["id"] == "104")["referred_by"] = "asha.rao@example.com"
    HUB._save(data)
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    assert status(rid) == "discovered"                                            # verification failed
    assert any(c["id"] == "104" for c in HUB._load()["contacts"])                  # Dina's record still there
    assert not db.connect().execute("SELECT 1 FROM suppression").fetchone()       # no suppression, not closed
    ev = db.connect().execute("SELECT detail FROM audit_events WHERE action = 'verify_failed'").fetchone()
    assert "hubspot:contact/104" in ev["detail"]


def test_other_people_are_untouched_everywhere(client):
    praxis = next(c for c in ALL_CONNECTORS if c.name == "praxis")
    before = {c.name: sorted(f.pointer for f in c.discover("dina.shah@example.com")) for c in ALL_CONNECTORS}
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    assert status(rid) == "erased"
    after = {c.name: sorted(f.pointer for f in c.discover("dina.shah@example.com")) for c in ALL_CONNECTORS}
    assert before == after and sum(len(v) for v in after.values()) > 0
    assert praxis.db["agent_memories"].find_one({"_id": "mem-2"})                  # org-wide row


def test_failure_stops_the_request_and_a_rerun_finishes_it(client):
    class Flaky(HubSpotMockConnector):
        failed_once = False

        def erase(self, pointer, action, email, phone):
            if pointer.endswith("call/c1") and not Flaky.failed_once:
                Flaky.failed_once = True
                raise RuntimeError("vendor timeout")
            return super().erase(pointer, action, email, phone)

    from app import erasure
    flaky = Flaky(state=HUB.state)
    others = [c for c in ALL_CONNECTORS if c.name != "hubspot"]
    rid = discovered(client)
    approve(client, rid)
    conn = db.connect()
    with pytest.raises(erasure.StepError):
        erasure.erase(conn, int(rid), "bot", [flaky] + others)
    assert status(rid) == "approved"                                              # not closed, nothing claimed
    assert not conn.execute("SELECT 1 FROM suppression").fetchone()
    erasure.erase(conn, int(rid), "bot", [flaky] + others)                        # safe to repeat
    assert status(rid) == "erased"
    assert flaky.discover("asha.rao@example.com") == []   # everything is in the vault (out of HubSpot)
    held = conn.execute("SELECT COUNT(*) FROM holds WHERE pointer = 'hubspot:call/c1'").fetchone()[0]
    assert held == 1                                       # held exactly once, not twice, after the re-run
    # the first run copied it, failed to remove it, and kept that copy out of the holds; the re-run made one more copy
    assert conn.execute("SELECT kept_in FROM holds WHERE pointer = 'hubspot:call/c1'").fetchone()[0] == "vault"


def test_holds_are_deleted_by_the_timer_only_after_the_period(client):
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    praxis = next(c for c in ALL_CONNECTORS if c.name == "praxis")
    assert praxis.db["cli_gateway_audit"].find_one({"_id": "aud-1"})["restricted"] is True
    assert holds.run_due(conn, today=date(2027, 5, 31)) == {"deleted": 0, "manual": 0, "frozen": 0}   # day before
    assert praxis.db["cli_gateway_audit"].find_one({"_id": "aud-1"})
    assert holds.run_due(conn, today=date(2027, 6, 1)) == {"deleted": 1, "manual": 0, "frozen": 0}    # on the day
    assert praxis.db["cli_gateway_audit"].find_one({"_id": "aud-1"}) is None
    assert praxis.db["cli_gateway_audit"].find_one({"_id": "aud-2"})                     # other people's rows stay
    assert conn.execute("SELECT status FROM holds WHERE retention_class = 'processing_log'").fetchone()["status"] == "deleted"
    assert conn.execute("SELECT 1 FROM audit_events WHERE action = 'hold_expired_deleted'").fetchone()


def test_a_hold_can_only_be_extended_with_a_reason(client):
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    hid = conn.execute("SELECT id FROM holds WHERE retention_class = 'processing_log'").fetchone()["id"]
    with pytest.raises(ValueError):
        holds.extend(conn, hid, "2027-01-01", "dispute", "harsh")      # shorter
    with pytest.raises(ValueError):
        holds.extend(conn, hid, "2028-01-01", " ", "harsh")            # no reason
    holds.extend(conn, hid, "2028-01-01", "dispute with customer", "harsh")
    assert holds.run_due(conn, today=date(2027, 7, 1)) == {"deleted": 0, "manual": 0, "frozen": 0}


def test_retention_policy_dates():
    from app import retention_policy as rp
    from datetime import datetime, timezone
    now = datetime(2026, 12, 18, tzinfo=timezone.utc)
    assert rp.hold_until("processing_log", "2026-06-01T10:00:00+00:00", now) == "2027-06-01"   # 1 year from the record
    assert rp.hold_until("personal_data", "2026-12-01T00:00:00+00:00", now) == "2027-12-01"    # Rule 8(3): 1 year from last processing
    assert rp.hold_until("billing", "2020-01-01T00:00:00+00:00", now) == "2027-12-30"          # longest applies
    assert rp.hold_until("processing_log", "2020-01-01", now) == "2026-12-18"                  # expired: due now, not the past
    assert rp.hold_until("processing_log", None, now) == "2027-12-18"                          # no date: count from today
    with pytest.raises(ValueError):
        rp.hold_until("made_up_class", None)


def test_personal_data_is_kept_restricted_for_a_year_then_deleted_by_the_timer(client):
    """DPDP Rule 8(3): an erasure request removes data from active use at once, but the copy is kept a year."""
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    h = conn.execute("SELECT * FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()
    assert h["retention_class"] == "personal_data" and h["hold_until"] > date.today().isoformat()
    from app import vault
    assert not any(c["id"] == "101" for c in HUB._load()["contacts"])     # out of HubSpot at once (never emailed again)
    assert h["kept_in"] == "vault" and vault.get(conn, h["vault_copy_id"])["record"]["email"] == "asha.rao@example.com"
    assert holds.run_due(conn, today=date.today()) == {"deleted": 0, "manual": 0, "frozen": 0}
    far = date.fromisoformat(h["hold_until"])
    holds.run_due(conn, today=far)
    with pytest.raises(vault.VaultError):                                  # the kept copy is destroyed after the year
        vault.get(conn, h["vault_copy_id"])


def test_no_connector_uses_a_no_minimum_class():
    from app import retention_policy as rp
    for c in ALL_CONNECTORS:
        for email in ("asha.rao@example.com", "dina.shah@example.com", "chen.li@example.net"):
            for f in c.discover(email, None):
                assert f.retention_class in rp.POLICY
