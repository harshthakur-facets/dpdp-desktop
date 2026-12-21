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


def _live_on_dummy(monkeypatch, token, optout=None):
    from testbed.hubspot_dummy import runner
    from testbed.hubspot_dummy.server import DummyHubSpot
    from app.connectors.hubspot_live import HubSpotLiveConnector
    hs = DummyHubSpot()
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
