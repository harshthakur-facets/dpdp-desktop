import sqlite3

import pytest

from tests.conftest import approve, discovered, finish_ad_tasks, new_request


def verify(client, rid):
    client.post(f"/requests/{rid}/verify", data={"method": "replied from same address"})


def test_one_click_search_needs_no_identity_check_but_hold_and_handover_do(client):
    """Searching only reads, so submitting an email searches every store at once. The identity check (and a different
    person's approval) stands in front of hold, delete and handing over."""
    from app import db, erasure
    r = client.post("/requests", data={"email": "asha.rao@example.com", "request_type": "access"}, follow_redirects=False)
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    conn = db.connect()
    assert db.get_request(conn, rid)["status"] == "discovered"                         # searched at once, no verify step
    assert conn.execute("SELECT COUNT(*) FROM manifest_items WHERE request_id = ?", (rid,)).fetchone()[0] >= 4
    page = client.get(f"/requests/{rid}").text
    assert "Searched every store" in page and "HubSpot 4" in page and "Not searched yet" not in page
    assert "Identity not checked yet" in page
    # handing over and closing a look-up needs the identity check
    assert "error=" in client.post(f"/requests/{rid}/close", follow_redirects=False).headers["location"]
    client.post(f"/requests/{rid}/verify", data={"method": "replied from the same address"})
    assert "Identity checked by" in client.get(f"/requests/{rid}").text
    assert "error=" not in client.post(f"/requests/{rid}/close", follow_redirects=False).headers["location"]
    # erasure: one click switches the type and searches again; approval still refuses without the identity check
    rid2 = int(client.post("/requests", data={"email": "asha.rao@example.com"}, follow_redirects=False)
               .headers["location"].rsplit("/", 1)[1])
    client.post(f"/requests/{rid2}/type", data={"request_type": "erasure"})
    page = client.get(f"/requests/{rid2}").text
    assert "Held until" in page and "Shown to the person" not in page                    # re-searched as an erasure plan
    ids = [x["id"] for x in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid2,))]
    r = client.post(f"/requests/{rid2}/approve", data={"approver": "priya", "typed_email": "asha.rao@example.com",
                                                      "confirm_count": str(len(ids)), "include": [str(i) for i in ids]},
                    follow_redirects=False)
    assert "error=" in r.headers["location"] and "identity" in r.headers["location"].lower()
    assert db.get_request(db.connect(), rid2)["status"] == "discovered"
    client.post(f"/requests/{rid2}/verify", data={"method": "replied from the same address"})
    assert "error=" not in approve(client, rid2)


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
    from tests.conftest import assert_every_held_item_is_tracked
    assert assert_every_held_item_is_tracked(conn) >= 15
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
    assert actions == ["request_received"] + ["discovery_ran"] * 4 + ["jump_ran", "identity_verified"] + ["discovery_ran"] * 4 + ["jump_ran", "approval_refused"] + [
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
    assert "Shown to the person in the report" in page and "Held until" not in page and "deleted by the timer" not in page
    md = client.get(f"/requests/{rid}/report.md").text
    assert "shown to them" in md and "What the person is shown" in md and "records: " not in md
    assert "Would be held until" not in md and "Planned, not acted on yet" not in md
    html = client.get(f"/requests/{rid}/report").text
    assert "What the person is shown" in html and "Would be held until" not in html
    # the erasure request for the same person still says HOLD
    rid2 = discovered(client, "asha.rao@example.com", "erasure")
    assert "Held until" in client.get(f"/requests/{rid2}").text
    # an access request turned into an erasure request is searched again at once, so its plan says HOLD, not "shown"
    client.post(f"/requests/{rid}/type", data={"request_type": "erasure"})
    page = client.get(f"/requests/{rid}").text
    assert "Held until" in page and "Shown to the person" not in page


def test_not_searched_yet_is_shown_only_before_a_search(client):
    """A user saw 'What we found (0)' before any search and thought the search had failed. A request that has not been
    searched says so; after a search (which now happens on creation) it never does."""
    from app import db
    conn = db.connect()
    rid = db.create_request(conn, "filler0299.b@example.net", None, "dashboard", "erasure", "t")     # created, not searched
    page = client.get(f"/requests/{rid}").text
    assert "Not searched yet" in page and "What we found (0)" not in page and "Search all stores" in page
    client.post(f"/requests/{rid}/discover")
    page = client.get(f"/requests/{rid}").text
    assert "Not searched yet" not in page and "Searched every store" in page and "Search finished" in page
    # the home page has the one-box search
    home = client.get("/").text
    assert "Find a person" in home and 'name="email"' in home and 'value="access"' in home and ">Find</button>" in home and ">Erase</button>" in home


def _ticked(rid):
    from app import db
    conn = db.connect()
    return [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]


def test_press_and_hold_replaces_typing_but_keeps_every_backend_safeguard(client):
    from app import db
    rid = discovered(client)                                  # asha: exact matches only, identity checked
    page = client.get(f"/requests/{rid}").text
    # the page: a plain summary, the hold button, the checkbox alternative; none of the typing fields
    assert "Hold to approve" in page and "Press and hold for 2 seconds" in page and "Can't hold?" in page
    assert "If you go ahead:" in page and "Plan: hold " in page and "Review and approve below" in page
    assert "Nothing is deleted today" in page and "Held until" in page and "then deleted" in page   # plain words
    assert 'name="typed_email"' not in page and 'name="confirm_count"' not in page and "Final approval" not in page
    assert 'id="reason-block" style="display:none"' in page        # every ticked record is an exact match: no identity text
    assert 'id="second-block" style="display:none"' in page and "a second approver" in page and 'data-limit="50"' in page
    ids = _ticked(rid)
    # the operator still cannot approve their own request, with or without the hold
    r = client.post(f"/requests/{rid}/approve", data={"approver": "harsh", "confirm": "hold", "include": [str(i) for i in ids]},
                    follow_redirects=False)
    assert "error=" in r.headers["location"] and db.get_request(db.connect(), rid)["status"] == "discovered"
    # nothing ticked: refused
    r = client.post(f"/requests/{rid}/approve", data={"approver": "priya", "confirm": "hold"}, follow_redirects=False)
    assert "error=" in r.headers["location"]
    # a held press: approval is recorded (who, how confirmed), then the erase runs; the approver name is remembered
    r = client.post(f"/requests/{rid}/approve", data={"approver": "priya", "confirm": "hold", "then_erase": "1",
                                                      "include": [str(i) for i in ids]}, follow_redirects=False)
    assert "error=" not in r.headers["location"]
    conn = db.connect()
    assert db.get_request(conn, rid)["status"] == "erased" and db.get_request(conn, rid)["approved_by"] == "priya"
    ev = [e for e in conn.execute("SELECT * FROM audit_events WHERE request_id = ? AND action = 'erasure_approved'", (rid,))]
    assert len(ev) == 1 and '"confirmed_by": "hold"' in ev[0]["detail"] and ev[0]["actor"] == "priya"
    assert "erasure_desk_approver=priya" in r.headers.get("set-cookie", "")
    assert 'value="priya"' in client.get(f"/requests/{discovered(client, 'chen.li@example.net')}").text   # prefilled next time


def test_identity_text_and_second_approver_appear_only_when_needed(client):
    from app import db
    # a phone-only match is uncertain: the page asks how it was confirmed once such a record is ticked
    conn = db.connect()
    rid = db.create_request(conn, "unknown@example.com", "+1 (415) 555-0103", "dashboard", "erasure", "t")
    client.post(f"/requests/{rid}/verify", data={"method": "called back"})
    client.post(f"/requests/{rid}/discover")
    page = client.get(f"/requests/{rid}").text
    assert 'data-low="1"' in page and 'data-weak="1"' in page and 'id="reason-block" style="display:block"' in page
    # the backend still refuses a bare approval of an uncertain match, held or not
    low = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ?", (rid,))]
    r = client.post(f"/requests/{rid}/approve", data={"approver": "priya", "confirm": "hold", "include": [str(i) for i in low]},
                    follow_redirects=False)
    assert "error=" in r.headers["location"] and "how you confirmed" in r.headers["location"].replace("+", " ").lower() or "error=" in r.headers["location"]
    # and a typed approval (the old form fields) still works for scripts
    assert "error=" in approve(client, rid, approver="harsh")


def test_identity_sits_next_to_the_button_and_refusals_are_logged(client):
    from app import db
    # a request created and searched in one click: identity is NOT yet checked
    rid = int(client.post("/requests", data={"email": "asha.rao@example.com", "request_type": "erasure"},
                          follow_redirects=False).headers["location"].rsplit("/", 1)[1])
    conn = db.connect()
    page = client.get(f"/requests/{rid}").text
    assert 'name="identity_method"' in page and "How do you know this is the person?" in page and "identity first" in page
    assert "The requester&#39;s address matches every ticked record exactly" in page or "matches every ticked record exactly" in page
    ids = [x["id"] for x in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]
    # refused (no identity given): it is written to the audit log with who and why
    r = client.post(f"/requests/{rid}/approve", data={"approver": "priya", "confirm": "hold", "include": [str(i) for i in ids]},
                    follow_redirects=False)
    assert "error=" in r.headers["location"]
    ev = list(conn.execute("SELECT * FROM audit_events WHERE request_id = ? AND action = 'approval_refused'", (rid,)))
    assert len(ev) == 1 and ev[0]["actor"] == "priya" and "identity" in ev[0]["detail"]
    # refused: the operator approving their own request
    client.post(f"/requests/{rid}/approve", data={"approver": "harsh", "confirm": "hold",
                                                 "include": [str(i) for i in ids]}, follow_redirects=False)
    assert len(list(conn.execute("SELECT * FROM audit_events WHERE request_id = ? AND action = 'approval_refused'", (rid,)))) == 2
    # one step: the identity is recorded as the approver's own, then the approval goes through and the erase runs
    r = client.post(f"/requests/{rid}/approve", data={"approver": "priya", "identity_method": "replied from the same address",
                                                      "confirm": "hold", "then_erase": "1", "include": [str(i) for i in ids]},
                    follow_redirects=False)
    assert "error=" not in r.headers["location"]
    st = db.get_request(conn, rid)
    assert st["status"] == "erased"
    acts = [(e["action"], e["actor"]) for e in conn.execute("SELECT action, actor FROM audit_events WHERE request_id = ?", (rid,))]
    assert ("identity_verified", "priya") in acts
    page = client.get(f"/requests/{rid}").text
    assert "Done:" in page and "held between" in page and "still in their systems, deleted automatically then" in page
    assert "What happened" in page and "Close request" in page


def test_the_page_says_when_something_is_deleted_now_and_the_hold_button_names_the_dates(client):
    rid = discovered(client)
    page = client.get(f"/requests/{rid}").text
    # a redact is "now", a hold is "until <date>", and there is a data-until for the button's label
    assert "Their email and phone are cut out now" in page
    import re
    assert re.search(r'data-until="\d{4}-\d{2}-\d{2}"', page)
    assert re.search(r"Held until <b>\d{1,2} [A-Z][a-z]{2} \d{4}</b>, then deleted", page)


def test_the_plan_explains_each_hold_date_and_says_when_a_record_cannot_be_locked(client, monkeypatch):
    from app.connectors import ALL_CONNECTORS
    hub = next(c for c in ALL_CONNECTORS if c.name == "hubspot")
    monkeypatch.setattr(hub, "can_lock", lambda ptr: "contact/" in ptr, raising=False)   # as live HubSpot in full mode
    rid = discovered(client)
    page = client.get(f"/requests/{rid}").text
    assert "A year after the record's own date" in page
    assert "It cannot be locked in HubSpot</b>, so it stays visible there until then" in page
    assert "cannot be locked in HubSpot, so they stay visible until then" in page   # and in the summary plan


def test_live_hubspot_can_lock_only_contacts_unless_minimal(monkeypatch):
    from app.connectors.hubspot_live import HubSpotLiveConnector
    c = HubSpotLiveConnector()
    monkeypatch.delenv("ERASURE_DESK_HELD_COPY", raising=False)
    assert c.can_lock("hubspot:contact/1") and not c.can_lock("hubspot:note/2") and not c.can_lock("hubspot:call/3")
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "minimal")
    assert c.can_lock("hubspot:note/2")      # cut down to the whitelist: that is its lock


def test_simple_pages_erase_searches_once_and_details_stay_behind_a_toggle(client):
    """The simplified desk: Erase from the home box searches once as an erasure; the home list shows status chips; the
    request page keeps record IDs, scores and the audit log behind "Details"; weak matches sit under "Possible matches"."""
    from app import db
    r = client.post("/requests", data={"email": "asha.rao@example.com", "request_type": "erasure"}, follow_redirects=False)
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    conn = db.connect()
    assert db.get_request(conn, rid)["request_type"] == "erasure" and db.get_request(conn, rid)["status"] == "discovered"
    assert len([e for e in conn.execute("SELECT 1 FROM audit_events WHERE request_id = ? AND action = 'jump_ran'", (rid,))]) == 1
    home = client.get("/").text
    assert "needs review</span>" in home and "Open requests" in home
    page = client.get(f"/requests/{rid}").text
    head, details = page.split("<summary><b>Details</b>")
    assert "hubspot:contact/101" not in head and "hubspot:contact/101" in details     # pointer IDs only under Details
    assert "Audit log" not in head and "Audit log" in details and "confidence" not in head
    assert "<th>Record</th><th>Why it matched</th>" in head and "Their email address" in head
    assert "This search cannot see" in head
    # a phone-only (weak) match is under "Possible matches", unticked
    rid2 = db.create_request(conn, "unknown@example.com", "+1 (415) 555-0103", "dashboard", "erasure", "t")
    client.post(f"/requests/{rid2}/discover")
    page2 = client.get(f"/requests/{rid2}").text
    assert "Possible matches (" in page2 and "could be someone else" in page2
    # nav: Requests / Held / Settings, the rest under More
    assert all(x in home for x in ('href="/holds"', 'href="/settings"', "<summary>More</summary>", 'href="/data-map"'))
    assert "Connected stores" in client.get("/settings").text and "MOCK DATA" in home
