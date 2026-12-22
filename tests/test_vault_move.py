"""Held records are MOVED into the desk's encrypted vault: copied, checked, then removed from their store. A copy that
fails stops the delete; the timer destroys the copy on its date; nothing is ever written back to a store."""

from datetime import date

import pytest

from app import db, erasure, holds, vault
from app.connectors import ALL_CONNECTORS
from tests.conftest import approve, discovered

HUB = ALL_CONNECTORS[0]


def _hub_ids():
    return {c["id"] for c in HUB._load()["contacts"]}


def test_round_trip_is_encrypted_and_checked(client):
    conn = db.connect()
    snap = {"store": "hubspot", "pointer": "hubspot:contact/9", "record": {"email": "zoe@example.com", "firstname": "Zoe"},
            "linked": [{"collection": "notes", "id": "n9", "record": {"body": "call zoe@example.com"}}]}
    cid = vault.put(conn, 1, "hubspot", "hubspot:contact/9", snap, "full")
    row = conn.execute("SELECT * FROM vault_copies WHERE id = ?", (cid,)).fetchone()
    assert b"zoe" not in bytes(row["ciphertext"]) and row["linked"] == 1          # nothing readable at rest
    assert vault.get(conn, cid) == snap                                          # decrypts to exactly what was taken
    tampered = bytearray(row["ciphertext"]); tampered[-5] ^= 1
    conn.execute("UPDATE vault_copies SET ciphertext = ? WHERE id = ?", (bytes(tampered), cid))
    with pytest.raises(vault.VaultError, match="cannot be decrypted"):
        vault.get(conn, cid)
    with pytest.raises(vault.VaultError, match="empty"):
        vault.put(conn, 1, "hubspot", "hubspot:contact/8", {"record": {}}, "full")
    vault.destroy(conn, cid)
    with pytest.raises(vault.VaultError, match="destroyed"):
        vault.get(conn, cid)


def test_a_wrong_key_cannot_read_a_copy(client, monkeypatch):
    from cryptography.fernet import Fernet
    conn = db.connect()
    cid = vault.put(conn, 1, "hubspot", "hubspot:contact/9", {"record": {"email": "zoe@example.com"}}, "full")
    monkeypatch.setenv("ERASURE_DESK_VAULT_KEY", Fernet.generate_key().decode())
    with pytest.raises(vault.VaultError, match="wrong key"):
        vault.get(conn, cid)


def test_a_copy_that_fails_stops_the_delete_of_that_record(client, monkeypatch):
    """Never delete before the copy is verified: the contact stays in HubSpot, nothing is closed, a re-run finishes."""
    rid = int(discovered(client))
    assert "error=" not in approve(client, rid)
    conn = db.connect()
    real_put = vault.put

    def broken(conn_, rid_, store, pointer, snap, mode):
        if pointer == "hubspot:contact/101":
            raise vault.VaultError("disk full")
        return real_put(conn_, rid_, store, pointer, snap, mode)
    monkeypatch.setattr(vault, "put", broken)
    with pytest.raises(erasure.StepError, match="could not be copied into the vault, so they were NOT removed"):
        erasure.erase(conn, rid, "bot")
    assert "101" in _hub_ids()                                                   # still in HubSpot, untouched
    assert db.get_request(conn, rid)["status"] == "approved"
    assert not conn.execute("SELECT 1 FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()
    res = {r["pointer"]: r["result"] for r in conn.execute("SELECT pointer, result FROM manifest_items WHERE request_id = ?", (rid,))}
    assert res["hubspot:contact/101"] == "vault_failed"
    assert any(e["action"] == "vault_copy_failed" for e in conn.execute("SELECT action FROM audit_events WHERE request_id = ?", (rid,)))
    monkeypatch.setattr(vault, "put", real_put)                                 # fixed: run again
    erasure.erase(conn, rid, "bot")
    assert db.get_request(conn, rid)["status"] == "erased" and "101" not in _hub_ids()
    h = conn.execute("SELECT * FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()
    assert h["kept_in"] == "vault" and vault.get(conn, h["vault_copy_id"])["record"]["id"] == "101"


def test_the_contact_copy_carries_its_linked_activities_and_who_approved(client):
    rid = int(discovered(client))
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    h = conn.execute("SELECT * FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()
    copy = vault.get(conn, h["vault_copy_id"])
    assert {(l["collection"], l["id"]) for l in copy["linked"]} >= {("calls", "c1"), ("notes", "n1")}
    assert copy["approved_by"] == "priya" and copy["request_id"] == rid and copy["hold_until"] == h["hold_until"]
    assert copy["identity_hash"] and "asha" not in copy["identity_hash"]


def test_the_timer_destroys_vault_copies_on_their_date_and_leaves_frozen_ones(client):
    rid = int(discovered(client))
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    rows = conn.execute("SELECT * FROM holds WHERE kept_in = 'vault'").fetchall()
    frozen = rows[0]
    holds.freeze(conn, frozen["id"], "dispute raised by the customer, ref 42", "counsel")
    holds.run_due(conn, today=date(2030, 1, 1))
    for h in rows:
        alive = conn.execute("SELECT ciphertext IS NOT NULL FROM vault_copies WHERE id = ?", (h["vault_copy_id"],)).fetchone()[0]
        status = conn.execute("SELECT status FROM holds WHERE id = ?", (h["id"],)).fetchone()[0]
        if h["id"] == frozen["id"]:
            assert alive and status == "held"
        else:
            assert not alive and status == "deleted"


def test_a_released_copy_is_only_shown_never_put_back(client, monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_VAULT_APPROVERS", "counsel")
    rid = int(discovered(client))
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    hid = conn.execute("SELECT id FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()["id"]
    vid = vault.request_access(conn, hid, "legal-ops", "court order ref 123/2027 (Delhi HC)", "email,company", 24)
    vault.decide(conn, vid, "counsel", True)
    out = vault.read(conn, vid, "legal-ops", {c.name: c for c in ALL_CONNECTORS})
    assert out["fields"] == {"email": "asha.rao@example.com", "company": "Acme Cloud"}
    assert "101" not in _hub_ids()                                               # HubSpot is not given the record back


def test_held_page_says_where_each_record_is(client):
    rid = int(discovered(client))
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    page = client.get("/holds").text
    assert "<b>Vault</b> (encrypted)" in page and "removed from HubSpot" in page and "In Praxis" in page


def test_migrate_moves_records_held_in_place(client, monkeypatch):
    from app import migrate_holds
    monkeypatch.setenv("ERASURE_DESK_HOLD_IN", "store")         # the old way: held inside HubSpot
    rid = int(discovered(client))
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    assert "101" in _hub_ids()
    monkeypatch.delenv("ERASURE_DESK_HOLD_IN")
    dry = migrate_holds.run(conn)                                                # dry run: lists, changes nothing
    assert "hubspot:contact/101" in dry["would_move"] and "101" in _hub_ids()
    assert all(p.startswith("praxis:") for p in dry["stay_in_place"])
    assert not conn.execute("SELECT 1 FROM vault_copies").fetchone()
    out = migrate_holds.run(conn, apply=True)
    assert set(out["moved"]) == set(dry["would_move"]) and not out["failed"]
    assert "101" not in _hub_ids()
    h = conn.execute("SELECT * FROM holds WHERE pointer = 'hubspot:contact/101'").fetchone()
    assert h["kept_in"] == "vault" and h["status"] == "held" and vault.get(conn, h["vault_copy_id"])["migrated"] is True
    assert migrate_holds.run(conn, apply=True)["moved"] == []                   # a second run has nothing left to move


# --- the real HubSpot connector, over HTTP, against the dummy HubSpot ------------------------------------------------

def _dummy(monkeypatch, tmp_path):
    from tests.test_hubspot_dummy import _live_on_dummy
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "v.db"))
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", "0")
    return _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)


def _erasure_on(c, email):
    from app.discovery import run_discovery
    conn = db.connect()
    rid = db.create_request(conn, email, None, "dashboard", "erasure", "t")
    erasure.verify_identity(conn, rid, "t", "replied from the same address")
    run_discovery(conn, rid, "t", [c])
    ids = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]
    erasure.approve(conn, rid, "priya", "t", email, include_ids=ids, confirm_count=len(ids))
    return conn, rid


def test_dummy_hubspot_contact_and_activities_leave_hubspot_and_their_copies_read_back(monkeypatch, tmp_path):
    from tests.test_hubspot_dummy import _note, _person
    hs, srv, c, _ = _dummy(monkeypatch, tmp_path)
    try:
        me = _person(hs, "david.bloch@example.com")
        note = _note(hs, "Asked about pricing.", contact=me)
        call = _note(hs, "Intro call", contact=me, kind="calls", field="hs_call_body")
        conn, rid = _erasure_on(c, "david.bloch@example.com")
        erasure.erase(conn, rid, "bot", [c])
        assert db.get_request(conn, rid)["status"] == "erased"                  # the re-check found nothing left
        assert me not in hs.objects["contacts"]                                  # permanent (GDPR) delete
        assert "david.bloch@example.com" in hs.blocklist
        assert hs.objects["notes"].get(note) is None or hs.objects["notes"][note]["archived"]
        assert hs.objects["calls"].get(call) is None or hs.objects["calls"][call]["archived"]
        h = {x["pointer"]: x for x in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,))}
        assert {x["kept_in"] for x in h.values()} == {"vault"} and len(h) == 3
        contact = vault.get(conn, h[f"hubspot:contact/{me}"]["vault_copy_id"])
        assert contact["record"]["email"] == "david.bloch@example.com" and contact["record"]["firstname"] == "Priya"
        assert {l["collection"] for l in contact["linked"]} == {"notes", "calls"}   # its activities as they were
        n = vault.get(conn, h[f"hubspot:note/{note}"]["vault_copy_id"])
        assert n["record"]["hs_note_body"] == "Asked about pricing." and n["links"]["contacts"] == [me]
        from app import ad_audiences
        assert not [t for t in ad_audiences.tasks(conn, rid) if t["status"] == "open"]   # no opt-out task: contact is gone
    finally:
        srv.stop()


def test_dummy_hubspot_a_failed_copy_leaves_the_record_and_its_contact(monkeypatch, tmp_path):
    from tests.test_hubspot_dummy import _note, _person
    hs, srv, c, _ = _dummy(monkeypatch, tmp_path)
    try:
        me = _person(hs, "david.bloch@example.com")
        note = _note(hs, "Asked about pricing.", contact=me)
        conn, rid = _erasure_on(c, "david.bloch@example.com")
        real = c.snapshot
        monkeypatch.setattr(c, "snapshot", lambda p: (_ for _ in ()).throw(RuntimeError("timeout")) if "note/" in p else real(p))
        with pytest.raises(erasure.StepError, match="NOT removed"):
            erasure.erase(conn, rid, "bot", [c])
        assert not hs.objects["notes"][note]["archived"]                        # the note is still there
        assert me in hs.objects["contacts"]                                     # and so is its contact (still findable)
        live = conn.execute("SELECT COUNT(*) FROM vault_copies WHERE ciphertext IS NOT NULL").fetchone()[0]
        assert live == 0                                                        # no stray copy of anything left in HubSpot
        monkeypatch.setattr(c, "snapshot", real)
        erasure.erase(conn, rid, "bot", [c])
        assert db.get_request(conn, rid)["status"] == "erased" and me not in hs.objects["contacts"]
    finally:
        srv.stop()


def test_dummy_hubspot_minimal_copies_keep_only_evidence(monkeypatch, tmp_path):
    from app.connectors.praxis_mongo import pseudonym
    from tests.test_hubspot_dummy import _note, _person
    hs, srv, c, _ = _dummy(monkeypatch, tmp_path)
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "minimal")
    try:
        me = _person(hs, "david.bloch@example.com")
        _note(hs, "Asked about pricing.", contact=me)
        conn, rid = _erasure_on(c, "david.bloch@example.com")
        erasure.erase(conn, rid, "bot", [c])
        h = conn.execute("SELECT * FROM holds WHERE pointer = ?", (f"hubspot:contact/{me}",)).fetchone()
        copy = vault.get(conn, h["vault_copy_id"])
        assert "@" not in str(copy["record"]) and copy["record"]["erasure_desk_email_hash"] == pseudonym("david.bloch@example.com")
        assert all("hs_note_body" not in l["record"] for l in copy["linked"])
        assert conn.execute("SELECT copy_mode FROM vault_copies WHERE id = ?", (h["vault_copy_id"],)).fetchone()[0] == "minimal"
    finally:
        srv.stop()


def test_dummy_hubspot_migration_moves_a_contact_held_in_place(monkeypatch, tmp_path):
    from app import migrate_holds
    from tests.test_hubspot_dummy import _note, _person
    hs, srv, c, _ = _dummy(monkeypatch, tmp_path)
    try:
        me = _person(hs, "david.bloch@example.com")
        note = _note(hs, "Asked about pricing.", contact=me)
        monkeypatch.setenv("ERASURE_DESK_HOLD_IN", "store")
        conn, rid = _erasure_on(c, "david.bloch@example.com")
        erasure.erase(conn, rid, "bot", [c])
        assert hs.objects["contacts"][me]["properties"]["erasure_desk_hold"] == "true"   # held in place, the old way
        monkeypatch.delenv("ERASURE_DESK_HOLD_IN")
        assert set(migrate_holds.run(conn, [c])["would_move"]) == {f"hubspot:contact/{me}", f"hubspot:note/{note}"}
        assert me in hs.objects["contacts"]                                     # the dry run changed nothing
        out = migrate_holds.run(conn, [c], apply=True)
        assert not out["failed"] and me not in hs.objects["contacts"]
        assert hs.objects["notes"].get(note) is None or hs.objects["notes"][note]["archived"]
        for h in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,)):
            assert h["kept_in"] == "vault" and vault.get(conn, h["vault_copy_id"])["record"]
    finally:
        srv.stop()


# --- found in live testing --------------------------------------------------------------------------------------------

def test_a_record_edited_after_the_plan_stops_the_erase(client):
    """The approver approved what the records said when the plan was made. If one is edited before the erase runs (here
    a note gains a new line), nothing is touched and the request goes back to review."""
    import json
    rid = int(discovered(client))
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM manifest_items WHERE request_id = ? AND version IS NULL AND include_item = 1",
                        (rid,)).fetchone()[0] == 0                                # every ticked record has its stamp
    data = HUB._load()
    next(n for n in data["notes"] if n["id"] == "n1")["body"] += " Follow-up: asked for pricing."
    HUB.state.write_text(json.dumps(data))
    r = client.post(f"/requests/{rid}/approve", data={"approver": "priya", "confirm": "hold", "then_erase": "1",
                                                      "include": [str(x["id"]) for x in conn.execute(
                                                          "SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]},
                    follow_redirects=False)
    assert "edited+after+the+plan" in r.headers["location"].replace("%20", "+") and "hubspot:note/n1" in r.headers["location"]
    assert db.get_request(conn, rid)["status"] == "discovered"                   # back to review
    assert "101" in _hub_ids() and not conn.execute("SELECT 1 FROM holds").fetchone()   # nothing was touched
    page = client.get(r.headers["location"]).text                                 # the message comes with its button
    assert "edited after the plan was shown" in page and f'action="/requests/{rid}/discover"' in page.split("That did not work")[1].split("</div>")[0]
    client.post(f"/requests/{rid}/discover")                                     # search again: the new plan has the new text
    assert "error=" not in approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    assert db.get_request(conn, rid)["status"] == "erased"


def test_a_second_erasure_with_nothing_new_can_be_approved_and_closed(client):
    """Live testing: a re-erase for someone already in the vault found nothing to tick, and the page offered no way to
    approve. Approving an empty plan re-checks that nothing is left and adds the suppression entry."""
    rid1 = int(discovered(client))
    approve(client, rid1)
    client.post(f"/requests/{rid1}/erase")
    rid2 = int(discovered(client))                                               # the same person asks again
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM manifest_items WHERE request_id = ?", (rid2,)).fetchone()[0] == 0
    page = client.get(f"/requests/{rid2}").text
    assert "Nothing new to erase" in page and 'id="hold-btn"' in page and "Already erased before" in page
    r = client.post(f"/requests/{rid2}/approve", data={"approver": "priya", "confirm": "hold", "then_erase": "1"},
                    follow_redirects=False)
    assert "error=" not in r.headers["location"], r.headers["location"]
    assert db.get_request(conn, rid2)["status"] == "erased"
    assert "error=" not in client.post(f"/requests/{rid2}/close", follow_redirects=False).headers["location"]
    assert "error=" in client.post(f"/requests/{rid1}/approve", data={"approver": "priya", "confirm": "hold"},
                                   follow_redirects=False).headers["location"]   # a real plan still needs a tick


def test_kept_on_purpose_counts_records_moved_to_the_vault(client):
    import json
    rid = int(discovered(client))
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    ev = conn.execute("SELECT detail FROM audit_events WHERE request_id = ? AND action = 'verify_passed'", (rid,)).fetchone()
    d = json.loads(ev["detail"])
    assert d["moved_to_vault"] == 7 and d["kept_on_purpose"] == d["moved_to_vault"] + d["held_in_place"] > 7


def test_dummy_hubspot_an_edited_note_stops_the_erase(monkeypatch, tmp_path):
    from tests.test_hubspot_dummy import _note, _person
    hs, srv, c, _ = _dummy(monkeypatch, tmp_path)
    try:
        me = _person(hs, "david.bloch@example.com")
        note = _note(hs, "Asked about pricing.", contact=me)
        conn, rid = _erasure_on(c, "david.bloch@example.com")
        assert conn.execute("SELECT version FROM manifest_items WHERE pointer = ?", (f"hubspot:note/{note}",)).fetchone()[0]
        import time
        time.sleep(1.1)                                                          # HubSpot's stamp has second precision here
        c._request("PATCH", f"/crm/v3/objects/notes/{note}", json={"properties": {"hs_note_body": "Asked about pricing. Call back."}})
        with pytest.raises(erasure.StepError, match="edited after the plan was shown"):
            erasure.erase(conn, rid, "bot", [c])
        assert me in hs.objects["contacts"] and not hs.objects["notes"][note]["archived"]
        assert db.get_request(conn, rid)["status"] == "discovered"
    finally:
        srv.stop()


def test_each_record_can_be_opened_before_and_shows_gone_after(client):
    rid = int(discovered(client))
    conn = db.connect()
    item = conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND pointer = 'hubspot:contact/101'", (rid,)).fetchone()["id"]
    url = f"/requests/{rid}/records/{item}"
    page = client.get(f"/requests/{rid}").text
    assert f'href="{url}"' in page and "Where it is: HubSpot, ID 101" in page
    view = client.get(url).text
    assert "It is in HubSpot now." in view and "asha.rao@example.com" in view
    approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    page = client.get(f"/requests/{rid}").text
    assert "Was here: HubSpot, ID 101" in page and "Check it is gone" in page
    view = client.get(url).text
    assert "<b>Not there.</b>" in view and "asha.rao@example.com" not in view.split("Not there")[1]
    held = conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND pointer LIKE 'praxis:%' AND result = 'held'", (rid,)).fetchone()
    assert "Its contents are not shown" in client.get(f"/requests/{rid}/records/{held['id']}").text
    assert conn.execute("SELECT COUNT(*) FROM audit_events WHERE request_id = ? AND action = 'record_viewed'", (rid,)).fetchone()[0] == 3
    assert client.get(f"/requests/{rid}/records/999999").status_code == 404


def test_live_hubspot_links_point_at_the_test_account_only(monkeypatch):
    from app.connectors.hubspot_live import HubSpotLiveConnector
    c = HubSpotLiveConnector()
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "248463046")
    monkeypatch.delenv("HUBSPOT_BASE_URL", raising=False)
    assert c.web_link("hubspot:contact/12") == "https://app.hubspot.com/contacts/248463046/record/0-1/12"
    assert c.web_link("hubspot:note/12") is None
    monkeypatch.setenv("HUBSPOT_BASE_URL", "http://127.0.0.1:1")
    assert c.web_link("hubspot:contact/12") is None
