"""The locked vault: held records stay sealed; release needs a request, a legal basis and a higher authority."""

import pytest

from app import db, vault
from app.connectors import ALL_CONNECTORS
from tests.conftest import approve, discovered

CONNECTORS = lambda: {c.name: c for c in ALL_CONNECTORS}  # noqa: E731


@pytest.fixture
def held(client, monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_VAULT_APPROVERS", "counsel, ciso")
    monkeypatch.setenv("ERASURE_DESK_APPROVERS", "priya")          # the DPO who approves deletions
    rid = discovered(client)
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    hid = conn.execute("SELECT id FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()["id"]
    return conn, hid, rid


def ask(conn, hid, scope="email,company", hours=24, who="legal-ops", basis="court order ref 123/2027 (Delhi HC)"):
    return vault.request_access(conn, hid, who, basis, scope, hours)


def test_held_records_are_invisible_to_normal_searches(held):
    conn, hid, rid = held
    for c in ALL_CONNECTORS:
        assert c.discover("asha.rao@example.com") == []
    page = db.connect().execute("SELECT pointer FROM holds WHERE id = ?", (hid,)).fetchone()
    assert "asha" not in page["pointer"]                      # the holds list shows a pointer, never values


def test_nobody_can_read_without_an_approved_request(held):
    conn, hid, rid = held
    vid = ask(conn, hid)
    with pytest.raises(vault.VaultError):
        vault.read(conn, vid, "legal-ops", CONNECTORS())      # still only requested


def test_request_must_name_who_basis_and_a_minimum_scope(held):
    conn, hid, rid = held
    with pytest.raises(vault.VaultError):
        vault.request_access(conn, hid, "", "court order ref 123/2027", "email")
    with pytest.raises(vault.VaultError):
        vault.request_access(conn, hid, "legal-ops", "need it", "email")             # no real legal basis
    for bad in ("", "all", "*", "existence,email"):
        with pytest.raises(vault.VaultError):
            vault.request_access(conn, hid, "legal-ops", "court order ref 123/2027", bad)
    with pytest.raises(vault.VaultError):
        vault.request_access(conn, hid, "legal-ops", "court order ref 123/2027", "email", hours=500)


def test_approval_needs_a_separate_higher_authority(held):
    conn, hid, rid = held
    vid = ask(conn, hid)
    for who in ("priya", "legal-ops", "random-person", "mailbox-bot"):   # DPO, requester, outsider, bot
        with pytest.raises(vault.VaultError):
            vault.decide(conn, vid, who, True)
    vault.decide(conn, vid, "counsel", True, "reviewed order")
    assert conn.execute("SELECT status FROM vault_requests").fetchone()["status"] == "approved"


def test_fails_closed_when_no_vault_approvers_are_set(held, monkeypatch):
    conn, hid, rid = held
    monkeypatch.delenv("ERASURE_DESK_VAULT_APPROVERS")
    vid = ask(conn, hid)
    with pytest.raises(vault.VaultError):
        vault.decide(conn, vid, "counsel", True)


def test_release_is_minimum_scope_and_only_for_the_requester(held):
    conn, hid, rid = held
    vid = ask(conn, hid, scope="email,company")
    vault.decide(conn, vid, "counsel", True, narrow_to="company")           # approver narrows
    with pytest.raises(vault.VaultError):
        vault.read(conn, vid, "someone-else", CONNECTORS())
    out = vault.read(conn, vid, "legal-ops", CONNECTORS())
    assert out["fields"] == {"company": "Acme Cloud"}                       # email and phone were never returned
    assert "asha" not in str(out)


def test_approver_can_narrow_but_never_widen(held):
    conn, hid, rid = held
    vid = ask(conn, hid, scope="company")
    with pytest.raises(vault.VaultError):
        vault.decide(conn, vid, "counsel", True, narrow_to="company,phone")


def test_existence_scope_returns_no_fields(held):
    conn, hid, rid = held
    vid = ask(conn, hid, scope="existence")
    vault.decide(conn, vid, "ciso", True)
    out = vault.read(conn, vid, "legal-ops", CONNECTORS())
    assert out["exists"] is True and "fields" not in out


def test_access_is_time_limited(held):
    conn, hid, rid = held
    vid = ask(conn, hid, hours=1)
    vault.decide(conn, vid, "counsel", True)
    conn.execute("UPDATE vault_requests SET expires_at = '2000-01-01T00:00:00+00:00'")
    conn.commit()
    with pytest.raises(vault.VaultError):
        vault.read(conn, vid, "legal-ops", CONNECTORS())
    assert conn.execute("SELECT status FROM vault_requests").fetchone()["status"] == "expired"


def test_denied_request_cannot_be_read_and_needs_a_reason(held):
    conn, hid, rid = held
    vid = ask(conn, hid)
    with pytest.raises(vault.VaultError):
        vault.decide(conn, vid, "counsel", False, "")
    vault.decide(conn, vid, "counsel", False, "order does not name this person")
    with pytest.raises(vault.VaultError):
        vault.read(conn, vid, "legal-ops", CONNECTORS())


def test_every_step_is_in_the_audit_log(held):
    conn, hid, rid = held
    vid = ask(conn, hid)
    vault.decide(conn, vid, "counsel", True)
    vault.read(conn, vid, "legal-ops", CONNECTORS())
    vid2 = ask(conn, hid, who="auditor")
    vault.decide(conn, vid2, "ciso", False, "not needed")
    actions = [e["action"] for e in conn.execute("SELECT action FROM audit_events WHERE request_id = ?", (rid,))]
    for a in ("vault_access_requested", "vault_access_approved", "vault_record_read", "vault_access_denied"):
        assert a in actions
    detail = conn.execute("SELECT detail FROM audit_events WHERE action = 'vault_record_read'").fetchone()["detail"]
    assert "asha" not in detail.lower() and "Acme" not in detail            # the log records fields, never values


def test_cannot_read_a_record_after_the_timer_deleted_it(held):
    from datetime import date
    from app import holds
    conn, hid, rid = held
    vid = ask(conn, hid)
    vault.decide(conn, vid, "counsel", True)
    holds.run_due(conn, today=date(2099, 1, 1))
    with pytest.raises(vault.VaultError):
        vault.read(conn, vid, "legal-ops", CONNECTORS())
    with pytest.raises(vault.VaultError):
        ask(conn, hid)                                                      # nothing left to ask for


def test_the_vault_pages_work_end_to_end(client, held):
    conn, hid, rid = held
    assert "Locked vault" in client.get("/vault").text
    r = client.post("/vault/request", data={"hold_id": hid, "requester": "legal-ops",
        "legal_basis": "court order ref 123/2027", "scope": "company", "hours": 2}, follow_redirects=False)
    assert "ok=" in r.headers["location"]
    vid = conn.execute("SELECT id FROM vault_requests").fetchone()["id"]
    r = client.post(f"/vault/{vid}/decide", data={"approver": "priya", "decision": "approve"}, follow_redirects=False)
    assert "error=" in r.headers["location"]                                # the DPO cannot release
    client.post(f"/vault/{vid}/decide", data={"approver": "counsel", "decision": "approve"})
    page = client.post(f"/vault/{vid}/read", data={"reader": "legal-ops"}).text
    assert "Acme Cloud" in page and "asha" not in page.lower()
