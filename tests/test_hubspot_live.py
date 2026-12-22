"""The real HubSpot connector, tested against a FAKE HubSpot (httpx MockTransport). Nothing here touches the internet."""

import json
import re

import httpx
import pytest

from app.connectors.hubspot_live import HubSpotError, HubSpotLiveConnector

TOKEN = "pat-na1-SECRET-TOKEN-VALUE"


class FakeHubSpot:
    def __init__(self, portal=111, page_size=100, throttle_first=False):
        self.portal, self.page_size, self.throttle_first = portal, page_size, throttle_first
        self.calls: list[tuple[str, str, dict]] = []
        self.contacts = {
            "101": {"email": "asha.rao@example.com", "phone": "+91 98000 00101", "firstname": "Asha", "jobtitle": "Head",
                    "lastmodifieddate": "2026-06-01T00:00:00Z"},
            "102": {"email": "someone.else@example.org", "phone": "98000 00101", "firstname": "Other",
                    "lastmodifieddate": "2026-05-01T00:00:00Z"},
            "103": {"email": "dina.shah@example.com", "phone": "", "firstname": "Dina", "lastmodifieddate": "2026-04-01T00:00:00Z"},
        }
        self.assoc = {("101", "calls"): ["11"], ("101", "notes"): ["21"], ("102", "calls"): ["12"], ("103", "notes"): ["23"]}
        self.activities = {"calls": {"11": {"hs_timestamp": "2026-03-01T00:00:00Z"}, "12": {"hs_timestamp": "2026-02-01T00:00:00Z"}},
                           "notes": {"21": {"hs_timestamp": "2026-03-02T00:00:00Z", "hs_note_body": "intro call"},
                                     "22": {"hs_timestamp": "2026-03-03T00:00:00Z",
                                            "hs_note_body": "Acme: met Dina, intro by asha.rao@example.com"},
                                     "23": {"hs_timestamp": "2026-03-04T00:00:00Z", "hs_note_body": "dina follow up"}}}
        self.client = httpx.Client(base_url="https://api.hubapi.com", transport=httpx.MockTransport(self.handle))

    def _page(self, rows, body):
        start = int(body.get("after") or 0)
        chunk = rows[start:start + self.page_size]
        out = {"results": chunk}
        if start + self.page_size < len(rows):
            out["paging"] = {"next": {"after": str(start + self.page_size)}}
        return out

    def handle(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else {}
        path = req.url.path
        self.calls.append((req.method, path, {"headers": dict(req.headers), "body": body, "params": dict(req.url.params)}))
        if self.throttle_first:
            self.throttle_first = False
            return httpx.Response(429, headers={"Retry-After": "2"}, json={"message": "rate limit"})
        if path == "/account-info/v3/details":
            return httpx.Response(200, json={"portalId": self.portal})
        if req.method == "POST" and path == "/crm/v3/objects/contacts/search":
            rows = []
            for g in body["filterGroups"]:
                f = g["filters"][0]
                for cid, p in self.contacts.items():
                    if f["propertyName"] == "hs_additional_emails" and f["value"] in p.get("hs_additional_emails", "").split(";"):
                        rows.append({"id": cid, "properties": p})
                    if f["propertyName"] == "email" and p["email"] == f["value"]:
                        rows.append({"id": cid, "properties": p})
                    if f["propertyName"] == "hs_searchable_calculated_phone_number" and \
                            re.sub(r"\D", "", p["phone"])[-10:] == f["value"]:
                        rows.append({"id": cid, "properties": p})
            seen, uniq = set(), []
            for r in rows:
                if r["id"] not in seen:
                    seen.add(r["id"]); uniq.append(r)
            return httpx.Response(200, json=self._page(uniq, body))
        m = re.fullmatch(r"/crm/v4/objects/(\w+)/(\d+)/associations/contacts", path)
        if m and m[1] != "contacts":  # who else is on this call or task
            ids = [cid for (cid, kind), xs in self.assoc.items() if kind == m[1] and m[2] in xs]
            return httpx.Response(200, json={"results": [{"toObjectId": int(i), "associationTypes": []} for i in ids]})
        m = re.fullmatch(r"/crm/v4/objects/contacts/(\d+)/associations/(\w+)", path)
        if m:
            ids = self.assoc.get((m[1], m[2]), [])
            return httpx.Response(200, json={"results": [{"toObjectId": int(i), "associationTypes": []} for i in ids]})
        m = re.fullmatch(r"/crm/v3/objects/(\w+)/batch/read", path)
        if m:
            res = []
            for i in body["inputs"]:
                rec = self.contacts.get(i["id"]) if m[1] == "contacts" else self.activities.get(m[1], {}).get(i["id"])
                if rec:
                    res.append({"id": i["id"], "properties": {k: v for k, v in rec.items() if k in body["properties"]}})
            return httpx.Response(200, json={"results": res})
        if req.method == "POST" and re.fullmatch(r"/crm/v3/objects/(tasks|calls|meetings|emails)/search", path):
            return httpx.Response(200, json={"total": 0, "results": []})
        if req.method == "POST" and path == "/crm/v3/properties/contacts":
            return httpx.Response(201, json=body)
        if req.method == "POST" and path == "/crm/v3/objects/notes/search":
            needle = body["filterGroups"][0]["filters"][0]["value"]
            rows = [{"id": i, "properties": p} for i, p in self.activities["notes"].items() if needle in p["hs_note_body"].lower()]
            return httpx.Response(200, json=self._page(rows, body))
        m = re.fullmatch(r"/crm/v3/objects/notes/(\w+)", path)
        if m and req.method == "GET":
            rec = self.activities["notes"].get(m[1])
            return httpx.Response(200, json={"id": m[1], "properties": {"hs_note_body": rec["hs_note_body"]}}) if rec \
                else httpx.Response(404, json={"message": "gone"})
        if m and req.method == "PATCH":
            self.activities["notes"][m[1]]["hs_note_body"] = body["properties"]["hs_note_body"]
            return httpx.Response(200, json={})
        if req.method == "PATCH" and path.startswith("/crm/v3/objects/contacts/"):
            cid = path.rsplit("/", 1)[1]
            self.contacts[cid].update(body["properties"])
            return httpx.Response(200, json={})
        if req.method == "POST" and path == "/crm/v3/objects/contacts/gdpr-delete":
            self.contacts.pop(body["objectId"], None)
            return httpx.Response(204)
        if req.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(500, json={"message": f"fake has no route for {req.method} {path}"})


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", TOKEN)
    for k in ("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID"):
        monkeypatch.delenv(k, raising=False)


def conn_for(fake):
    return HubSpotLiveConnector(client=fake.client, sleep=lambda s: None)


def test_discovers_contact_activities_and_text_mentions():
    fake = FakeHubSpot()
    found = {f.pointer: f for f in conn_for(fake).discover("Asha.Rao@example.com", "+91 98000 00101")}
    assert found["hubspot:contact/101"].matched_on == "email" and found["hubspot:contact/101"].confidence == "high"
    assert found["hubspot:call/11"].record_date == "2026-03-01T00:00:00Z"            # period runs from the record's own date
    assert found["hubspot:note/21"].action == "delete" and found["hubspot:note/22"].action == "redact"
    assert found["hubspot:contact/102"].confidence == "low" and found["hubspot:call/12"].confidence == "low"  # phone-only match
    assert "hubspot:contact/103" not in found and "hubspot:note/23" not in found      # other people untouched
    assert all(f.retention_class == "personal_data" for f in found.values())
    assert "asha" not in " ".join(f.summary for f in found.values()).lower()          # summaries carry no values


def test_phone_is_searched_without_country_code():
    fake = FakeHubSpot()
    conn_for(fake).discover("asha.rao@example.com", "+91 98000 00101")
    sent = [c[2]["body"] for c in fake.calls if c[1] == "/crm/v3/objects/contacts/search"]
    filters = [f for body in sent for g in body["filterGroups"] for f in g["filters"]]   # HubSpot takes 5 groups a search
    assert {"propertyName": "hs_searchable_calculated_phone_number", "operator": "CONTAINS_TOKEN", "value": "9800000101"} in filters


def test_uses_bearer_token_and_reads_only():
    fake = FakeHubSpot()
    conn_for(fake).discover("asha.rao@example.com")
    assert all(c[2]["headers"]["authorization"] == f"Bearer {TOKEN}" for c in fake.calls)
    writes = [c for c in fake.calls if c[0] in ("PATCH", "PUT", "DELETE") or "gdpr" in c[1]]
    assert writes == []
    assert all(c[0] in ("GET", "POST") and (c[0] == "GET" or c[1].endswith(("/search", "/batch/read"))) for c in fake.calls)


def test_follows_paging():
    fake = FakeHubSpot(page_size=1)
    fake.contacts["104"] = {"email": "asha.rao@example.com", "phone": "", "lastmodifieddate": "2026-01-01T00:00:00Z"}
    pointers = {f.pointer for f in conn_for(fake).discover("asha.rao@example.com")}
    assert {"hubspot:contact/101", "hubspot:contact/104"} <= pointers


def test_retries_when_rate_limited_and_waits():
    fake = FakeHubSpot(throttle_first=True)
    waits = []
    c = HubSpotLiveConnector(client=fake.client, sleep=waits.append)
    assert c.discover("asha.rao@example.com")
    assert 2.0 in waits                                   # honoured Retry-After


def test_token_missing_is_a_clear_error_and_token_never_leaks(monkeypatch, caplog):
    monkeypatch.delenv("HUBSPOT_ACCESS_TOKEN")
    with pytest.raises(HubSpotError, match="HUBSPOT_ACCESS_TOKEN"):
        conn_for(FakeHubSpot()).discover("a@example.com")
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", TOKEN)
    bad = httpx.Client(base_url="https://api.hubapi.com", transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "bad"})))
    with pytest.raises(HubSpotError) as e:
        HubSpotLiveConnector(client=bad, sleep=lambda s: None).discover("a@example.com")
    assert TOKEN not in str(e.value) and TOKEN not in repr(HubSpotLiveConnector()) and TOKEN not in caplog.text


def test_changes_are_blocked_by_default():
    fake = FakeHubSpot()
    c = conn_for(fake)
    assert c.can_erase is False
    for call in (lambda: c.erase("hubspot:contact/101", "delete", "asha.rao@example.com", None),
                 lambda: c.lock("hubspot:contact/101", "asha.rao@example.com", "2027-01-01")):
        with pytest.raises(PermissionError):
            call()
    assert [x for x in fake.calls if x[0] != "GET" and not x[1].endswith(("/search", "/batch/read"))] == []


def test_switch_without_the_right_portal_still_blocks(monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
    fake = FakeHubSpot(portal=999)                        # a different (e.g. production) account
    c = conn_for(fake)
    with pytest.raises(PermissionError):                  # no portal id named
        c.erase("hubspot:contact/101", "delete", "asha.rao@example.com", None)
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "111")
    with pytest.raises(PermissionError):                  # token belongs to portal 999, not 111
        c.erase("hubspot:contact/101", "delete", "asha.rao@example.com", None)
    assert "101" in fake.contacts and not any("gdpr" in x[1] for x in fake.calls)


def test_sandbox_writes_work_only_when_switch_and_portal_match(monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "111")
    fake = FakeHubSpot(portal=111)
    c = conn_for(fake)
    assert c.erase("hubspot:contact/101", "delete", "asha.rao@example.com", None) == "deleted"
    gdpr = [x for x in fake.calls if "gdpr-delete" in x[1]]
    assert len(gdpr) == 1 and gdpr[0][2]["body"] == {"objectId": "101"}            # permanent delete, by id
    assert "101" not in fake.contacts and "103" in fake.contacts                    # only that person
    assert c.erase("hubspot:contact/101", "delete", "asha.rao@example.com", None) == "deleted"  # repeat is harmless in the fake
    assert c.erase("hubspot:call/11", "delete", "asha.rao@example.com", None) == "archived_recoverable"
    assert c.erase("hubspot:note/22", "redact", "asha.rao@example.com", None) == "redacted"
    assert "asha" not in fake.activities["notes"]["22"]["hs_note_body"] and "Dina" in fake.activities["notes"]["22"]["hs_note_body"]


def test_lock_tags_contacts_and_leaves_other_records_to_a_person(monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "111")
    fake = FakeHubSpot(portal=111)
    c = conn_for(fake)
    assert c.lock("hubspot:contact/101", "asha.rao@example.com", "2027-12-18") == "held"
    assert fake.contacts["101"]["erasure_desk_hold_until"] == "2027-12-18"
    assert "hs_email_optout" not in fake.contacts["101"]                       # read-only in HubSpot: never written
    assert c.take_followups() == ["hubspot_optout"] and c.take_followups() == []  # a person opts them out instead
    assert c.lock("hubspot:call/11", "asha.rao@example.com", "2027-12-18") == "manual_task"
    # a held contact is no longer planned again, but still owns its calls
    found = {f.pointer for f in c.discover("asha.rao@example.com")}
    assert "hubspot:contact/101" not in found and "hubspot:call/11" in found
    assert "hubspot:contact/101" in c.leftover_scan("asha.rao@example.com")          # the wide scan still sees it


def test_leftover_scan_finds_contacts_and_mentions():
    fake = FakeHubSpot()
    left = set(conn_for(fake).leftover_scan("asha.rao@example.com"))
    assert left == {"hubspot:contact/101", "hubspot:note/22"}


def test_env_switch_selects_the_live_connector(monkeypatch):
    import importlib
    import app.connectors as pkg
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT", "live")
    assert type(pkg._hubspot()).__name__ == "HubSpotLiveConnector"
    monkeypatch.delenv("ERASURE_DESK_HUBSPOT")
    assert type(pkg._hubspot()).__name__ == "HubSpotMockConnector"


def test_full_request_with_the_live_connector_against_the_fake(monkeypatch, tmp_path):
    """Discovery, the human's approval, hold/redact, verification: the same flow as the mock, on the HubSpot API."""
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "111")
    monkeypatch.setenv("ERASURE_DESK_HOLD_IN", "store")     # the older hold-in-place path, kept as a fallback
    from app import db, erasure
    from app.discovery import run_discovery
    fake = FakeHubSpot(portal=111)
    live = conn_for(fake)
    conn = db.connect()
    rid = db.create_request(conn, "asha.rao@example.com", None, "dashboard", "erasure", "test")
    erasure.verify_identity(conn, rid, "test", "replied from the same address")
    run_discovery(conn, rid, "test", [live])
    ids = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE include_item = 1")]
    erasure.approve(conn, rid, "priya", "test", "asha.rao@example.com", include_ids=ids, confirm_count=len(ids))
    out = erasure.erase(conn, rid, "bot", [live])
    # the contact is locked; the call and the note cannot be tagged in HubSpot, but are still HELD and tracked (not "manual")
    assert out.get("redacted") == 1 and out.get("held") == 3 and out.get("manual_task", 0) == 0
    holds = {h["pointer"]: h for h in conn.execute("SELECT * FROM holds WHERE request_id = ?", (rid,))}
    assert set(holds) == {"hubspot:contact/101", "hubspot:call/11", "hubspot:note/21"}
    assert holds["hubspot:contact/101"]["restricted"] == 1 and holds["hubspot:call/11"]["restricted"] == 0
    assert all(h["hold_until"] and h["status"] == "held" for h in holds.values())
    items = {r["pointer"]: r for r in conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,))}
    assert "cannot lock" in items["hubspot:call/11"]["note"]
    assert db.get_request(conn, rid)["status"] == "erased"
    from app import ad_audiences
    assert "hubspot_optout" in {t["platform"] for t in ad_audiences.tasks(conn, rid) if t["status"] == "open"}
    with pytest.raises(erasure.StepError, match="manual task"):
        erasure.close(conn, rid, "bot")


def test_pages_say_live_hubspot_not_mock(monkeypatch, tmp_path, client):
    """Found when the desk was pointed at the real test account: the pages still said 'mock'."""
    from app.connectors import mode_label
    from app.connectors.hubspot_mock import HubSpotMockConnector
    monkeypatch.delenv("HUBSPOT_BASE_URL", raising=False)
    monkeypatch.delenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", raising=False)
    monkeypatch.delenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", raising=False)
    live = HubSpotLiveConnector()
    assert mode_label(live)["label"] == "LIVE HubSpot, read-only" and mode_label(live)["live"]
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "1")
    monkeypatch.setenv("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", "248463046")
    assert mode_label(live)["label"] == "LIVE HubSpot, test account 248463046"
    monkeypatch.setenv("HUBSPOT_BASE_URL", "http://127.0.0.1:9")
    assert "dummy" in mode_label(live)["label"] and not mode_label(live)["live"]
    monkeypatch.delenv("HUBSPOT_BASE_URL")
    assert mode_label(HubSpotMockConnector())["label"] == "mock"
    monkeypatch.setattr("app.main.ALL_CONNECTORS", [live])
    assert 'class="tag live">LIVE HubSpot, test account 248463046<' in client.get("/").text   # the top bar, not "MOCK DATA"
    page = client.get("/settings").text
    assert "LIVE HubSpot, test account 248463046" in page and "(mock" not in page.split("Connected stores")[1].split("Mailbox")[0]
    assert "test account 248463046 only" in page and "MOCK DATA" not in page and "Reset mock data" not in page
    dm = client.get("/data-map").text
    assert "hubspot (LIVE HubSpot, test account 248463046)" in dm
