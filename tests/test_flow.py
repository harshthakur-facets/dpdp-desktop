import sqlite3

import pytest

from tests.conftest import approve, discovered, finish_ad_tasks, new_request


def verify(client, rid):
    client.post(f"/requests/{rid}/verify", data={"method": "replied from same address"})


def test_discovery_needs_verification_first(client):
    rid = new_request(client, email="asha.rao@example.com")
    r = client.post(f"/requests/{rid}/discover", follow_redirects=False)
    assert "error=" in r.headers["location"]


def test_discovery_finds_contact_calls_and_notes(client):
    rid = discovered(client, "Asha.Rao@example.com", "access")
    page = client.get(f"/requests/{rid}").text
    for pointer in ["hubspot:contact/101", "hubspot:call/c1", "hubspot:note/n1", "hubspot:note/n2"]:
        assert pointer in page
    assert "hubspot:contact/104" not in page  # Dina is a different person
    assert "+91 98000 00101" not in page       # values are never stored or shown


def test_phone_only_match_is_low_confidence_and_unticked(client):
    from app import db
    from app.discovery import run_discovery
    conn = db.connect()
    rid = db.create_request(conn, "unknown@example.com", "+1 (415) 555-0103", "dashboard", "erasure", "test")
    assert run_discovery(conn, rid, "test") >= 2  # Chen's contact + call by phone; the jump may add more, all uncertain
    rows = conn.execute("SELECT confidence, include_item FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    assert all(x == ("low", 0) for x in [(r["confidence"], r["include_item"]) for r in rows])


def test_unknown_person_finds_nothing(client):
    rid = discovered(client, "nobody@example.com", "access")
    assert "Nothing found" in client.get(f"/requests/{rid}").text


def test_audit_log_is_append_only(client):
    from app import db
    conn = db.connect()
    db.create_request(conn, "a@example.com", None, "dashboard", "access", "test")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_events")


def test_full_erasure_flow(client):
    from app import db
    from app.connectors import ALL_CONNECTORS
    from app.erasure import is_suppressed
    rid = discovered(client)
    assert "error=" in approve(client, rid, approver="harsh")           # the preparer cannot approve
    assert "error=" not in approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    finish_ad_tasks(client, rid)
    client.post(f"/requests/{rid}/close")

    conn = db.connect()
    assert db.get_request(conn, rid)["status"] == "closed"
    hub = {r["pointer"]: r["result"] for r in conn.execute("SELECT * FROM manifest_items") if r["store"] == "hubspot"}
    # Rule 8(3): the person's own records are held (restricted copy for a year); only the shared note is redacted.
    assert hub == {"hubspot:contact/101": "held", "hubspot:call/c1": "held",
                   "hubspot:note/n1": "held", "hubspot:note/n2": "redacted"}
    hubspot = ALL_CONNECTORS[0]
    assert hubspot.discover("asha.rao@example.com") == []
    data = hubspot._load()
    n2 = next(n for n in data["notes"] if n["id"] == "n2")
    assert "dina.shah@example.com" in n2["body"] and "asha" not in n2["body"].lower()  # only Asha removed
    assert len(data["contacts"]) == 5                                              # Asha's copy is kept, restricted
    assert next(c for c in data["contacts"] if c["id"] == "101")["restricted"]
    assert is_suppressed(conn, "ASHA.RAO@example.com")
    actions = [e["action"] for e in conn.execute("SELECT action FROM audit_events WHERE request_id = ?", (rid,))]
    assert actions == ["request_received", "identity_verified"] + ["discovery_ran"] * 4 + ["jump_ran"] + [
        "erasure_approved", "ad_audiences_prepared", "erase_ran", "name_left_in_text", "needs_attention", "verify_passed", "suppression_added"] + ["manual_task_recorded"] * 4 + ["request_closed"]


def test_access_request_cannot_be_erased(client):
    rid = discovered(client, "chen.li@example.net", "access")
    assert "error=" in approve(client, rid)


def test_access_request_plan_says_show_not_hold_or_delete(client):
    """An access (look-up) request only shows the person what is held. Plan, request page and report must not say
    'HOLD ... deleted by the timer'."""
    from app import db
    rid = discovered(client, "asha.rao@example.com", "access")
    conn = db.connect()
    actions = {r["action"] for r in conn.execute("SELECT action FROM manifest_items WHERE request_id = ?", (rid,))}
    assert actions == {"show"} and conn.execute("SELECT COUNT(*) FROM manifest_items WHERE hold_until IS NOT NULL").fetchone()[0] == 0
    page = client.get(f"/requests/{rid}").text
    assert "SHOWN to the person in the access report" in page and "HOLD until" not in page and "deleted by the timer" not in page
    md = client.get(f"/requests/{rid}/report.md").text
    assert "shown to them" in md and "What the person is shown" in md and "records: " not in md
    assert "Would be held until" not in md and "Planned, not acted on yet" not in md
    html = client.get(f"/requests/{rid}/report").text
    assert "What the person is shown" in html and "Would be held until" not in html
    # the erasure request for the same person still says HOLD
    rid2 = discovered(client, "asha.rao@example.com", "erasure")
    assert "HOLD until" in client.get(f"/requests/{rid2}").text
    # an access request later turned into an erasure request must be searched again before it can be approved
    client.post(f"/requests/{rid}/type", data={"request_type": "erasure"})
    assert "error=" in approve(client, rid)
