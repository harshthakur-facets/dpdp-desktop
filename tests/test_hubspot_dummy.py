"""The dummy HubSpot behaves like the parts of HubSpot the connector relies on, and the real connector passes end to end
against it over real HTTP. All local, all invented data."""

import os

import pytest
from fastapi.testclient import TestClient

from testbed.hubspot_dummy.server import DummyHubSpot, make_app

FULL = {"Authorization": "Bearer dummy-sandbox-full"}
READONLY = {"Authorization": "Bearer dummy-sandbox-readonly"}


@pytest.fixture
def hs():
    return DummyHubSpot()


@pytest.fixture
def api(hs):
    return TestClient(make_app(hs))


def search(api, otype, filters, **kw):
    return api.post(f"/crm/v3/objects/{otype}/search", headers=FULL,
                    json={"filterGroups": [{"filters": filters}], "properties": ["email"], "limit": 100, **kw})


def test_auth_and_scopes(api):
    r = api.get("/account-info/v3/details")
    assert r.status_code == 401 and r.json()["category"] == "INVALID_AUTHENTICATION" and r.json()["correlationId"]
    assert api.get("/account-info/v3/details", headers=FULL).json()["portalId"] == 90000001
    r = api.patch("/crm/v3/objects/contacts/101", headers=READONLY, json={"properties": {"hs_email_optout": "true"}})
    assert r.status_code == 403 and r.json()["category"] == "MISSING_SCOPES"
    assert "crm.objects.contacts.write" in r.json()["errors"][0]["context"]["requiredGranularScopes"]


def test_search_rules(api):
    r = search(api, "contacts", [{"propertyName": "email", "operator": "EQ", "value": "MEERA.IYER@example.com"}])
    assert [x["id"] for x in r.json()["results"]] == ["104"]                       # EQ ignores case
    props = r.json()["results"][0]["properties"]
    assert {"hs_object_id", "createdate", "lastmodifieddate"} <= set(props)        # HubSpot adds these
    r = search(api, "contacts", [{"propertyName": "email", "operator": "EQ", "value": "old.lead@example.com"}])
    assert r.json()["total"] == 0                                                  # archived: invisible to search
    assert api.get("/crm/v3/objects/contacts/107?archived=true", headers=FULL).status_code == 200
    r = search(api, "notes", [{"propertyName": "hs_note_body", "operator": "CONTAINS_TOKEN", "value": "kiran.busy@example.com"}])
    assert r.json()["total"] == 130 and r.json()["paging"]["next"]["after"] == "100"
    assert search(api, "contacts", [], limit=201).status_code == 400
    assert search(api, "contacts", [{"propertyName": "nope", "operator": "EQ", "value": "x"}]).status_code == 400


def test_writes_follow_hubspot_rules(api, hs):
    r = api.patch("/crm/v3/objects/contacts/101", headers=FULL, json={"properties": {"erasure_desk_hold": "true"}})
    assert r.status_code == 400 and "PROPERTY_DOESNT_EXIST" in r.json()["message"]   # must be created first
    body = {"name": "erasure_desk_hold", "label": "x", "type": "string", "fieldType": "text", "groupName": "contactinformation"}
    assert api.post("/crm/v3/properties/contacts", headers=FULL, json=body).status_code == 201
    assert api.post("/crm/v3/properties/contacts", headers=FULL, json=body).status_code == 409
    r = api.post("/crm/v3/objects/calls/batch/read", headers=FULL, json={"properties": [], "inputs": [{"id": "2001"}, {"id": "999"}]})
    assert r.status_code == 207 and r.json()["errors"][0]["context"]["ids"] == ["999"]
    assert api.post("/crm/v3/objects/contacts/gdpr-delete", headers=FULL, json={"objectId": "101"}).status_code == 204
    assert "101" not in hs.objects["contacts"] and "asha.rao@example.com" in hs.blocklist
    assert "2001" in hs.objects["calls"] and "3000" not in hs.objects["notes"]       # calls stay behind, own notes go
    assert "3001" in hs.objects["notes"]                                             # the company's note stays


def test_rate_limits_answer_429_without_retry_after(hs):
    hs.burst_limit = 3
    api = TestClient(make_app(hs))
    codes = [api.get("/account-info/v3/details", headers=FULL) for _ in range(4)]
    assert [r.status_code for r in codes] == [200, 200, 200, 429]
    assert codes[0].headers["X-HubSpot-RateLimit-Remaining"] == "2"
    assert "Retry-After" not in codes[3].headers and codes[3].json()["category"] == "RATE_LIMITS"


def test_association_paging_past_500(api):
    r = api.get("/crm/v4/objects/contacts/105/associations/calls", headers=FULL, params={"limit": 500})
    assert len(r.json()["results"]) == 500 and r.json()["paging"]["next"]["after"] == "500"
    assert api.get("/crm/v4/objects/contacts/105/associations/calls", headers=FULL, params={"limit": 501}).status_code == 400


@pytest.fixture
def live_env(monkeypatch):
    from testbed.hubspot_dummy import runner

    def go(**kw):
        srv = runner.start(DummyHubSpot(**kw))
        monkeypatch.setenv("HUBSPOT_BASE_URL", srv.url)
        monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "dummy-sandbox-full")
        started.append(srv)
        return srv
    started = []
    yield go
    for s in started:
        s.stop()


def test_connector_finds_text_mentions_even_with_pessimistic_tokens(live_env):
    from app.connectors.hubspot_live import HubSpotLiveConnector
    live_env(tokeniser="strict")
    found = {f.pointer: f for f in HubSpotLiveConnector(min_interval=0.01).discover("asha.rao@example.com")}
    assert found["hubspot:note/3001"].action == "redact" and found["hubspot:task/3002"].action == "redact"
    assert "hubspot:note/3003" not in found


def test_connector_finds_a_second_address(live_env):
    from app.connectors.hubspot_live import HubSpotLiveConnector
    live_env()
    found = {f.pointer: f for f in HubSpotLiveConnector(min_interval=0.01).discover("farid.khan@example.net")}
    assert found["hubspot:contact/106"].matched_on == "secondary_email" and found["hubspot:contact/106"].confidence == "high"
    assert "Contact record with" in found["hubspot:contact/106"].summary
    assert "hs_object_id" not in found["hubspot:contact/106"].summary


def test_end_to_end_quick(tmp_path, monkeypatch):
    """The whole testbed run (minus the 650-record volume case), with 1 answer in 10 turned into a 429 or 502."""
    for k in ("HUBSPOT_ACCESS_TOKEN", "HUBSPOT_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "x.db"))
    from testbed.hubspot_e2e import run
    ck = run(quick=True, chaos=0.1, min_interval=0.1, out_dir=tmp_path)
    assert ck.failed == 0, [r for r in ck.rows if r[0] == "FAIL"]
    assert sum(1 for r in ck.rows if r[0] == "PASS") >= 40
    assert os.environ.get("HUBSPOT_BASE_URL") is None                               # leaves the terminal as it found it


def test_end_to_end_refuses_a_real_token(monkeypatch):
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "pat-na1-real-looking")
    from testbed.hubspot_e2e import run
    with pytest.raises(SystemExit):
        run(quick=True)


def test_minimal_held_copy_end_to_end(tmp_path, monkeypatch):
    """ERASURE_DESK_HELD_COPY=minimal on the live connector: held records are cut to the whitelist, over real HTTP."""
    for k in ("HUBSPOT_ACCESS_TOKEN", "HUBSPOT_BASE_URL", "ERASURE_DESK_HELD_COPY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "m.db"))
    from testbed.hubspot_e2e import run_minimal
    ck = run_minimal(min_interval=0.12, out_dir=tmp_path)
    assert ck.failed == 0, [r for r in ck.rows if r[0] == "FAIL"]
    assert sum(1 for r in ck.rows if r[0] == "PASS") >= 15
    assert os.environ.get("ERASURE_DESK_HELD_COPY") is None                          # default stays full


def test_full_is_still_the_default_for_the_live_connector(monkeypatch, tmp_path):
    """Without the switch, lock() only tags the contact: nothing is cut, and activities are left to a person."""
    monkeypatch.delenv("ERASURE_DESK_HELD_COPY", raising=False)
    from app import minimise
    assert minimise.mode() == "full"
    from testbed.hubspot_dummy import runner
    from testbed.hubspot_dummy.server import DummyHubSpot
    from app.connectors.hubspot_live import HubSpotLiveConnector
    hs = DummyHubSpot()
    srv = runner.start(hs)
    try:
        monkeypatch.setenv("HUBSPOT_BASE_URL", srv.url)
        monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "dummy-sandbox-full")
        monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
        monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "90000001")
        c = HubSpotLiveConnector(min_interval=0.01)
        assert c.lock("hubspot:contact/101", "asha.rao@example.com", "2027-12-31") == "held"
        assert c.lock("hubspot:call/2001", "asha.rao@example.com", "2027-12-31") == "manual_task"
        p = hs.snapshot()["objects"]["contacts"]["101"]["properties"]
        assert p["email"] == "asha.rao@example.com" and p["firstname"] == "Asha" and p["erasure_desk_hold"] == "true"
        assert hs.snapshot()["objects"]["calls"]["2001"]["properties"]["hs_call_body"]
    finally:
        srv.stop()


def test_dummy_refuses_read_only_properties_and_lowercases_emails(api, hs):
    """As real HubSpot does (seen on a developer test account): the email opt-out cannot be written, addresses are stored
    in lower case."""
    r = api.patch("/crm/v3/objects/contacts/101", headers=FULL, json={"properties": {"hs_email_optout": "true"}})
    assert r.status_code == 400 and "read only property" in r.json()["message"] and "READ_ONLY_VALUE" in r.json()["message"]
    assert hs.objects["contacts"]["104"]["properties"]["email"] == "meera.iyer@example.com"
    r = api.post("/communication-preferences/v4/statuses/asha.rao%40example.com/unsubscribe-all?channel=EMAIL", headers=FULL)
    assert r.status_code == 403                                                      # needs communication_preferences.write
    r = api.post("/communication-preferences/v4/statuses/asha.rao%40example.com/unsubscribe-all?channel=EMAIL",
                 headers={"Authorization": "Bearer dummy-sandbox-optout"})
    assert r.status_code == 200 and hs.objects["contacts"]["101"]["properties"]["hs_email_optout"] == "true"


def _live_on_dummy(monkeypatch, token, optout=None, **dummy):
    from testbed.hubspot_dummy import runner
    from testbed.hubspot_dummy.server import DummyHubSpot
    from app.connectors.hubspot_live import HubSpotLiveConnector
    dummy.setdefault("burst_limit", 100000)   # these tests space calls by 10 ms, far faster than the real connector (250 ms)
    hs = DummyHubSpot(**dummy)
    srv = runner.start(hs)
    monkeypatch.setenv("HUBSPOT_BASE_URL", srv.url)
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", token)
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "90000001")
    monkeypatch.delenv("ERASURE_DESK_HELD_COPY", raising=False)
    if optout:
        monkeypatch.setenv("ERASURE_DESK_HUBSPOT_OPTOUT", optout)
    else:
        monkeypatch.delenv("ERASURE_DESK_HUBSPOT_OPTOUT", raising=False)
    slept = []
    return hs, srv, HubSpotLiveConnector(min_interval=0.01, sleep=slept.append), slept


def test_lock_never_writes_the_read_only_opt_out(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full")
    try:
        assert c.lock("hubspot:contact/101", "asha.rao@example.com", "2027-12-31") == "held"
        p = hs.objects["contacts"]["101"]["properties"]
        assert p["erasure_desk_hold"] == "true" and p.get("hs_email_optout") != "true"
        assert c.take_followups() == ["hubspot_optout"]
    finally:
        srv.stop()


def test_opt_out_by_api_when_switched_on(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-optout", optout="api")
    try:
        assert c.lock("hubspot:contact/101", "asha.rao@example.com", "2027-12-31") == "held"
        assert hs.objects["contacts"]["101"]["properties"]["hs_email_optout"] == "true"
        assert "asha.rao@example.com" in hs.optouts and c.take_followups() == []
    finally:
        srv.stop()


def test_settle_waits_once_after_writes_and_deleted_children_are_already_gone(monkeypatch):
    hs, srv, c, slept = _live_on_dummy(monkeypatch, "dummy-sandbox-full")
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", "3")
    try:
        c.settle()
        assert 3.0 not in slept                                  # nothing written yet: no wait
        assert c.erase("hubspot:contact/101", "delete", "asha.rao@example.com", None) == "deleted"
        c.settle()
        assert slept.count(3.0) == 1
        # the contact's own delete already archived its call: deleting it again is not a failure
        assert c.erase("hubspot:call/2001", "delete", "asha.rao@example.com", None) == "already_gone"
    finally:
        srv.stop()


def test_a_longer_address_is_never_matched_or_damaged(monkeypatch):
    """Found on the real test account: a note holding priya.nair@example.com.au matched priya.nair@example.com and was
    turned into '[redacted].au'. An address only matches as a whole address, in search and in redaction."""
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full")
    try:
        mine = hs.add("notes", {"hs_note_body": "Ping priya.nair@example.com today.", "hs_timestamp": "2026-01-01"})
        au = hs.add("notes", {"hs_note_body": "Partner: priya.nair@example.com.au (Sydney office)", "hs_timestamp": "2026-01-01"})
        xp = hs.add("notes", {"hs_note_body": "Old alias xpriya.nair@example.com, do not use", "hs_timestamp": "2026-01-01"})
        both = hs.add("notes", {"hs_note_body": "cc priya.nair@example.com and priya.nair@example.com.au", "hs_timestamp": "2026-01-01"})
        found = {f.pointer for f in c.discover("priya.nair@example.com")}
        assert f"hubspot:note/{mine}" in found and f"hubspot:note/{both}" in found
        assert f"hubspot:note/{au}" not in found and f"hubspot:note/{xp}" not in found
        assert c.erase(f"hubspot:note/{both}", "redact", "priya.nair@example.com", None) == "redacted"
        assert hs.objects["notes"][both]["properties"]["hs_note_body"] == "cc [redacted] and priya.nair@example.com.au"
        c.erase_many([(f"hubspot:note/{mine}", "redact")], ["priya.nair@example.com"], None)
        assert hs.objects["notes"][mine]["properties"]["hs_note_body"] == "Ping [redacted] today."
        assert "priya.nair@example.com.au" in hs.objects["notes"][au]["properties"]["hs_note_body"]
    finally:
        srv.stop()


def test_an_unreadable_type_is_reported_not_silently_empty(monkeypatch, tmp_path):
    """Found on the real test account: no scope for email activities made the whole search return nothing. Now the other
    types are still searched, and the plan says loudly which part was not, and approval needs that acknowledged."""
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "g.db"))
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", unreadable=("emails",))
    try:
        from app import db, erasure
        from app.discovery import run_discovery
        conn = db.connect()
        rid = db.create_request(conn, "asha.rao@example.com", None, "dashboard", "erasure", "t")
        erasure.verify_identity(conn, rid, "t", "replied from the same address")
        run_discovery(conn, rid, "t", [c])
        ptrs = {r["pointer"] for r in conn.execute("SELECT pointer FROM manifest_items WHERE request_id = ?", (rid,))}
        assert "hubspot:contact/101" in ptrs and "hubspot:call/2001" in ptrs and "hubspot:email/2101" not in ptrs
        req = db.get_request(conn, rid)
        assert "incomplete" in req["needs_attention"] and "emails" in req["needs_attention"]
        g = erasure.guard_status(conn, rid)
        assert any("could not be searched" in x and "emails" in x for x in g["gaps"])
        ids = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]
        with pytest.raises(erasure.StepError, match="gaps"):
            erasure.approve(conn, rid, "priya", "t", "asha.rao@example.com", include_ids=ids, confirm_count=len(ids))
    finally:
        srv.stop()


def test_large_erasures_go_in_batches_of_100(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full")
    try:
        ids = [hs.add("notes", {"hs_note_body": f"note {n}", "hs_timestamp": "2026-01-01"}) for n in range(250)]
        quoted = [hs.add("notes", {"hs_note_body": f"from zed@example.com #{n}", "hs_timestamp": "2026-01-01"}) for n in range(120)]
        n0 = len(hs.log)
        out = c.erase_many([(f"hubspot:note/{i}", "delete") for i in ids] + [(f"hubspot:note/{i}", "redact") for i in quoted]
                           + [("hubspot:contact/101", "delete")], ["zed@example.com"], None)
        calls = hs.log[n0:]
        archives = [x for x in calls if x["path"].endswith("/batch/archive")]
        updates = [x for x in calls if x["path"].endswith("/batch/update")]
        assert len(archives) == 3 and len(updates) == 2 and len(calls) <= 10     # not 370 single calls
        assert all(hs.objects["notes"][i]["archived"] for i in ids)
        assert all("zed@" not in hs.objects["notes"][i]["properties"]["hs_note_body"] for i in quoted)
        assert "hubspot:contact/101" not in out and not hs.objects["contacts"]["101"]["archived"]   # contacts: GDPR delete, one by one
        assert set(out.values()) == {"archived_recoverable", "redacted"}
    finally:
        srv.stop()


# ---- the five known gaps: weak matches are shown as possible, never ticked, never touch strangers' text ----------------
def _person(hs, email, first="Priya", last="Nair", phone=None, **extra):
    props = {"email": email, "firstname": first, "lastname": last, **({"phone": phone} if phone else {}), **extra}
    return hs.add("contacts", props)


def _note(hs, body, contact=None, kind="notes", field="hs_note_body"):
    nid = hs.add(kind, {field: body, "hs_timestamp": "2026-01-01"})
    if contact:
        hs.link("contacts", contact, kind, nid)
    return nid


def _find(c, email, phone=None):
    return {f.pointer: f for f in c.discover(email, phone)}


def test_plus_addresses_are_weak_matches_never_auto_redacted(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)
    try:
        me = _person(hs, "priya.nair@example.com")
        tag = _person(hs, "priya.nair+events@example.com", last="N")
        other_domain = _person(hs, "priya.nair+x@example.org")
        near = _person(hs, "xpriya.nair+a@example.com")
        tag_note = _note(hs, "Signed up as priya.nair+events@example.com for the webinar.")
        both = _note(hs, "Mail priya.nair@example.com or priya.nair+events@example.com")
        tag_call = _note(hs, "Left word for priya.nair+events@example.com", kind="calls", field="hs_call_body")
        tag_activity = _note(hs, "tagged contact's own note", contact=tag)
        got = _find(c, "priya.nair@example.com")
        assert got[f"hubspot:contact/{me}"].confidence == "high"
        v = got[f"hubspot:contact/{tag}"]
        assert v.confidence == "low" and v.matched_on == "email_variant" and "weak match" in v.summary
        assert f"hubspot:contact/{other_domain}" not in got and f"hubspot:contact/{near}" not in got
        assert got[f"hubspot:note/{tag_note}"].confidence == "low" and got[f"hubspot:note/{tag_note}"].matched_on == "text_variant"
        assert got[f"hubspot:note/{both}"].confidence == "high"                      # the exact address is in it
        assert got[f"hubspot:call/{tag_call}"].confidence == "low"
        assert got[f"hubspot:note/{tag_activity}"].confidence == "low"               # hangs off the possible contact
        # exact-address matching stays strict: the tagged note is not redacted unless a person ticks that record
        assert c.erase(f"hubspot:note/{both}", "redact", "priya.nair@example.com", None) == "redacted"
        assert hs.objects["notes"][both]["properties"]["hs_note_body"] == "Mail [redacted] or priya.nair+events@example.com"
        assert c.erase(f"hubspot:note/{tag_note}", "redact", "priya.nair@example.com", None) == "redacted"   # ticked by a person
        assert "events@" not in hs.objects["notes"][tag_note]["properties"]["hs_note_body"]
        # a tagged request finds the plain mailbox as a possible match
        got = _find(c, "priya.nair+news@example.com")
        assert got[f"hubspot:contact/{me}"].confidence == "low" and got[f"hubspot:contact/{tag}"].confidence == "low"
    finally:
        srv.stop()


def test_address_inside_call_meeting_and_email_text(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)
    try:
        me = _person(hs, "priya.nair@example.com")
        call = _note(hs, "Voicemail: write to priya.nair@example.com instead.", kind="calls", field="hs_call_body")
        meet = _note(hs, "Attendees: priya.nair@example.com, ravi@example.com", kind="meetings", field="hs_meeting_body")
        mail = _note(hs, "Forwarded from priya.nair@example.com", kind="emails", field="hs_email_text", contact=me)
        subj = hs.add("emails", {"hs_email_subject": "Re: priya.nair@example.com renewal", "hs_timestamp": "2026-01-01"})
        unlinked = _note(hs, "Forwarded from priya.nair@example.com", kind="emails", field="hs_email_text")
        title = hs.add("calls", {"hs_call_title": "Call with priya.nair@example.com", "hs_timestamp": "2026-01-01"})
        stranger = _note(hs, "Call priya.nair@example.com.au", kind="calls", field="hs_call_body")
        got = _find(c, "priya.nair@example.com")
        for kind, rid in (("call", call), ("meeting", meet), ("call", title), ("email", subj)):
            f = got[f"hubspot:{kind}/{rid}"]
            assert f.confidence == "high" and f.action == "redact" and f.matched_on == "text", (kind, rid)
        assert got[f"hubspot:email/{mail}"].matched_on == "association"      # a linked email is found through its contact
        # HubSpot cannot search email BODIES: an unlinked one is out of reach, and the plan says so (a note, not a gap)
        assert f"hubspot:email/{unlinked}" not in got
        assert any("bodies of emails" in n for n in c.search_notes) and not c.search_gaps
        assert f"hubspot:call/{stranger}" not in got
        out = c.erase_many([(f"hubspot:{k}/{i}", "redact") for k, i in (("call", call), ("meeting", meet), ("email", mail), ("call", title))],
                           ["priya.nair@example.com"], None)
        assert set(out.values()) == {"redacted"}
        assert hs.objects["meetings"][meet]["properties"]["hs_meeting_body"] == "Attendees: [redacted], ravi@example.com"
        assert hs.objects["calls"][title]["properties"]["hs_call_title"] == "Call with [redacted]"
        assert "example.com.au" in hs.objects["calls"][stranger]["properties"]["hs_call_body"]    # untouched
    finally:
        srv.stop()


def test_notes_holding_only_a_phone_number_are_possible_and_the_shared_phone_caution_holds(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)
    try:
        me = _person(hs, "priya.nair@example.com", phone="+91 98000 00222")
        spaced = _note(hs, "Call her back on +91 98000 00222 after 6pm.")
        dashed = _note(hs, "mobile 098000-00222", kind="calls", field="hs_call_body")
        digits = _note(hs, "9800000222 is her mobile")
        other = _note(hs, "Call 98000 00223 tomorrow")                                  # one digit off: someone else
        got = _find(c, "priya.nair@example.com")
        for rid, kind in ((spaced, "note"), (dashed, "call"), (digits, "note")):
            f = got[f"hubspot:{kind}/{rid}"]
            assert f.confidence == "low" and f.matched_on == "phone_text" and "may belong to someone else" in f.summary
        assert f"hubspot:note/{other}" not in got
        # a person ticks one: the number goes, taken from her own contact even though the request gave none
        assert c.erase(f"hubspot:note/{spaced}", "redact", "priya.nair@example.com", None) == "redacted"
        assert hs.objects["notes"][spaced]["properties"]["hs_note_body"] == "Call her back on [redacted] after 6pm."
        # the same number on four contacts is a switchboard: free text is not searched for it, and the plan says so
        for n in range(3):
            _person(hs, f"desk{n}@example.com", first="Desk", last=str(n), phone="098000 00222")
        c.search_notes = []
        got = _find(c, "priya.nair@example.com")
        assert f"hubspot:note/{digits}" not in got and any("switchboard" in n for n in c.search_notes)
        assert me
    finally:
        srv.stop()


def test_spelled_out_addresses_and_name_only_notes_are_possible(monkeypatch):
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", tokeniser="strict", search_per_second=1000)
    try:
        me = _person(hs, "priya.nair@example.com")
        teacher = _person(hs, "priya.nair@example.org", city="Delhi")
        spelled = _note(hs, "<p>Her address is priya.nair at example dot com.</p>")
        bracket = _note(hs, "Write to priya [dot] nair [at] example [dot] com please")
        stranger_spelled = _note(hs, "Her address is priya.nair at example dot org.")
        name_only = _note(hs, "<p>Priya Nair from Kochi called about her invoice.</p>")
        name_with_other_email = _note(hs, "Priya Nair (priya.nair@example.org) asked about pricing.")
        name_of_other_contact = _note(hs, "Priya Nair, the Delhi teacher, asked about pricing.", contact=teacher)
        got = _find(c, "priya.nair@example.com")
        for rid in (spelled, bracket):
            f = got[f"hubspot:note/{rid}"]
            assert f.confidence == "low" and f.matched_on == "text_variant" and "spelled out" in f.summary
        n = got[f"hubspot:note/{name_only}"]
        assert n.confidence == "low" and n.matched_on == "name_text" and "another person may share the name" in n.summary
        for rid in (stranger_spelled, name_with_other_email, name_of_other_contact):
            assert f"hubspot:note/{rid}" not in got
        # ticking a spelled-out note removes it; ticking a name-only note changes nothing, so a person must edit it
        assert c.erase(f"hubspot:note/{spelled}", "redact", "priya.nair@example.com", None) == "redacted"
        assert hs.objects["notes"][spelled]["properties"]["hs_note_body"] == "<p>Her address is [redacted].</p>"
        assert c.erase(f"hubspot:note/{name_only}", "redact", "priya.nair@example.com", None) == "manual_task"
        assert "Priya Nair" in hs.objects["notes"][name_only]["properties"]["hs_note_body"]
        assert me
    finally:
        srv.stop()


def test_recycling_bin_is_named_in_the_plan_and_weak_matches_go_through_erase(monkeypatch, tmp_path):
    """The whole desk flow on the live connector: weak matches start ticked and are labelled, the plan says the bin was not searched, a
    person who ticks a name-only note gets a manual task, not a false 'redacted'."""
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "w.db"))
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", tokeniser="strict", search_per_second=1000)
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", "0")
    try:
        from app import db, erasure, report
        from app.discovery import run_discovery
        me = _person(hs, "priya.nair@example.com", phone="+91 98000 00222")
        _note(hs, "<p>Priya Nair from Kochi called about her invoice.</p>")
        spelled = _note(hs, "Her address is priya.nair at example dot com.")
        exact = _note(hs, "Reply from priya.nair@example.com: yes.")
        conn = db.connect()
        rid = db.create_request(conn, "priya.nair@example.com", None, "dashboard", "erasure", "t")
        erasure.verify_identity(conn, rid, "t", "replied from the same address")
        run_discovery(conn, rid, "t", [c])
        rows = {r["pointer"]: dict(r) for r in conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,))}
        assert rows[f"hubspot:note/{exact}"]["confidence"] == "high" and rows[f"hubspot:note/{spelled}"]["confidence"] == "low"
        assert all(r["include_item"] == 1 for r in rows.values())                # everything starts ticked
        g = erasure.guard_status(conn, rid)
        assert any("recycling bin" in n for n in g["notes"]) and not g["gaps"]
        assert "recycling bin" in report.to_markdown(report.build(conn, rid))
        assert "recycling bin" in __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
            __import__("app.main", fromlist=["app"]).app).get(f"/requests/{rid}").text
        ids = [r["id"] for r in rows.values() if r["confidence"] != "low" or r["matched_on"] == "name_text"]   # unticks the rest
        erasure.approve(conn, rid, "priya", "t", "priya.nair@example.com", include_ids=ids, confirm_count=len(ids),
                        reason="read the note, it is the same Priya Nair, confirmed by phone")
        erasure.erase(conn, rid, "bot", [c])
        res = {r["pointer"]: r["result"] for r in conn.execute("SELECT pointer, result FROM manifest_items WHERE request_id = ?", (rid,))}
        name_ptr = next(p for p, r in rows.items() if r["matched_on"] == "name_text")
        assert res[name_ptr] == "manual_task" and res[f"hubspot:note/{exact}"] == "redacted"
        assert me
    finally:
        srv.stop()


def test_a_stale_search_index_does_not_list_deleted_records(monkeypatch):
    """Found on the real test account: HubSpot's search kept showing deleted records for 10+ minutes, so the plan listed
    records already in the bin. Every hit is read back before it is listed."""
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", stale_search=True, search_per_second=1000)
    try:
        me = _person(hs, "priya.nair@example.com")
        gone_contact = _person(hs, "priya.nair+old@example.com")
        live_note = _note(hs, "Reply from priya.nair@example.com: yes.")
        dead_note = _note(hs, "Old reply from priya.nair@example.com")
        c.erase_many([(f"hubspot:note/{dead_note}", "delete")], ["priya.nair@example.com"], None)      # archived
        hs.gdpr_delete({"objectId": gone_contact})                                                      # permanently deleted
        assert hs.objects["notes"][dead_note]["archived"] and any(r["id"] == dead_note for r in
               hs.search("notes", {"filterGroups": [{"filters": [{"propertyName": "hs_note_body", "operator": "CONTAINS_TOKEN",
                                                                     "value": "priya.nair@example.com"}]}], "limit": 100})["results"])
        got = _find(c, "priya.nair@example.com")
        assert f"hubspot:contact/{me}" in got and f"hubspot:note/{live_note}" in got
        assert f"hubspot:note/{dead_note}" not in got and f"hubspot:contact/{gone_contact}" not in got
        assert f"hubspot:note/{dead_note}" not in c.leftover_scan("priya.nair@example.com")
    finally:
        srv.stop()


def test_a_filter_hubspot_refuses_is_isolated_and_named_not_fatal(monkeypatch):
    """Found on the real test account: searching email text answered 400 and the whole type was marked unreadable. Now each
    group is tried alone: the refused one is named in the plan, the rest still search."""
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", reject_filters=("hs_meeting_body",), search_per_second=1000)
    try:
        _person(hs, "priya.nair@example.com")
        call = _note(hs, "Voicemail for priya.nair@example.com", kind="calls", field="hs_call_body")
        meet = _note(hs, "Attendees: priya.nair@example.com", kind="meetings", field="hs_meeting_body")
        title = hs.add("meetings", {"hs_meeting_title": "Sync with priya.nair@example.com", "hs_timestamp": "2026-01-01"})
        c.search_gaps, c.search_notes = [], []
        got = _find(c, "priya.nair@example.com")
        assert f"hubspot:call/{call}" in got and f"hubspot:meeting/{meet}" not in got
        assert f"hubspot:meeting/{title}" in got                                                            # the other fields still search
        assert any("hs_meeting_body" in g and "refused" in g and "not searched" in g for g in c.search_gaps)   # needs acknowledging
        assert not any("priya.nair@" in g for g in c.search_gaps)                                          # no address in the plan
    finally:
        srv.stop()


def test_a_clean_research_clears_the_incomplete_banner_and_the_notes_stay_visible(monkeypatch, tmp_path):
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "b.db"))
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", "0")
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", unreadable=("meetings",), search_per_second=1000)
    try:
        from fastapi.testclient import TestClient
        from app import db, erasure
        from app.discovery import run_discovery
        from app.main import app
        me = _person(hs, "priya.nair@example.com")
        conn = db.connect()
        rid = db.create_request(conn, "priya.nair@example.com", None, "dashboard", "erasure", "t")
        erasure.verify_identity(conn, rid, "t", "replied from the same address")
        run_discovery(conn, rid, "t", [c])
        assert "incomplete" in db.get_request(conn, rid)["needs_attention"]
        page = TestClient(app).get(f"/requests/{rid}").text
        assert "<b>Please check:</b>" in page and "could not be searched" in page
        assert "bodies of emails" in page and "recycling bin" in page      # visible text, not only in the audit log
        hs.unreadable.clear()                                               # the scope is back: search again
        run_discovery(conn, rid, "t", [c])
        assert db.get_request(conn, rid)["needs_attention"] is None
        page = TestClient(app).get(f"/requests/{rid}").text
        assert "<b>Please check:</b>" not in page         # the banner is gone (the audit log keeps its history)
        assert "bodies of emails" in page and "recycling bin" in page      # the permanent notes remain
        assert any(e["action"] == "search_incomplete_cleared" for e in conn.execute("SELECT action FROM audit_events"))
        assert me
    finally:
        srv.stop()


def test_a_held_note_that_hubspot_cannot_lock_is_still_tracked_and_deleted_by_the_timer(monkeypatch, tmp_path):
    """Found on the real test account: in full mode a linked note cannot be tagged, the connector said 'manual task', and
    the note was never added to the holds table, so nothing would ever delete it or remind anyone."""
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "h.db"))
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SETTLE_SECONDS", "0")
    monkeypatch.setenv("ERASURE_DESK_HOLD_IN", "store")     # the older hold-in-place path, kept as a fallback
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)
    try:
        from datetime import date, timedelta
        from app import db, erasure, holds
        from app.discovery import run_discovery
        from tests.conftest import assert_every_held_item_is_tracked
        me = _person(hs, "david.bloch@example.com")
        note = _note(hs, "Asked about pricing.", contact=me)
        call = _note(hs, "Intro call", contact=me, kind="calls", field="hs_call_body")
        conn = db.connect()
        rid = db.create_request(conn, "david.bloch@example.com", None, "dashboard", "erasure", "t")
        erasure.verify_identity(conn, rid, "t", "replied from the same address")
        run_discovery(conn, rid, "t", [c])
        ids = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND include_item = 1", (rid,))]
        erasure.approve(conn, rid, "priya", "t", "david.bloch@example.com", include_ids=ids, confirm_count=len(ids))
        erasure.erase(conn, rid, "bot", [c])
        res = {r["pointer"]: r["result"] for r in conn.execute("SELECT pointer, result FROM manifest_items WHERE request_id = ?", (rid,))}
        assert res[f"hubspot:note/{note}"] == "held" and res[f"hubspot:call/{call}"] == "held"      # not 'manual_task'
        assert assert_every_held_item_is_tracked(conn, rid) == 3
        h = {x["pointer"]: x for x in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,))}
        assert h[f"hubspot:note/{note}"]["restricted"] == 0 and h[f"hubspot:contact/{me}"]["restricted"] == 1
        assert not hs.objects["notes"][note]["archived"]                                              # still there until its date
        # the timer deletes it when it falls due (the contact's own permanent delete may have taken it already)
        out = holds.run_due(conn, [c], date.today() + timedelta(days=400))
        assert out["deleted"] == 3 and out["manual"] == 0
        assert hs.objects["notes"].get(note) is None or hs.objects["notes"][note]["archived"]
        assert {x["status"] for x in conn.execute("SELECT status FROM holds WHERE request_id = ?", (rid,))} == {"deleted"}
    finally:
        srv.stop()
