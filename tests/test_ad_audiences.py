"""Ad platforms: the source list comes first, each platform is a tracked manual task, and nothing closes while one is open."""

import pytest

from app import ad_audiences, db


@pytest.fixture(autouse=True)
def _ad_tasks_on(monkeypatch):
    """These tests cover the ad-task path, which is closed for now and switched off by default."""
    monkeypatch.setenv("ERASURE_DESK_AD_TASKS", "1")
from app.connectors import ALL_CONNECTORS
from tests.conftest import approve, discovered, finish_ad_tasks


def _erased(client):
    rid = discovered(client)
    assert "error=" not in approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    return rid


def _lists():
    return {l["id"]: l["contact_ids"] for l in ALL_CONNECTORS[0]._load()["lists"]}


def test_source_lists_cleared_first_and_one_task_per_platform(client):
    before = _lists()
    rid = _erased(client)
    after = _lists()
    # Asha (101) leaves the Google and LinkedIn ad-sync lists; everyone else stays. Her contact is then moved to the vault
    # (removed from HubSpot), so she also leaves the non-ad list, as a deleted HubSpot contact does.
    assert after["L1"] == ["102", "104"] and after["L2"] == ["103"] and after["L3"] == before["L3"]
    assert before["L4"] == ["101", "105"] and after["L4"] == ["105"]
    tasks = {t["platform"]: t for t in ad_audiences.tasks(db.connect(), int(rid))}
    assert set(tasks) == {"hubspot_source", "google", "linkedin", "meta", "openai"}
    assert tasks["hubspot_source"]["status"] == "done" and tasks["hubspot_source"]["done_by"] == "erasure-desk"
    assert {p: tasks[p]["in_source"] for p in ("google", "linkedin", "meta")} == {"google": "yes", "linkedin": "yes", "meta": "no"}
    assert all(tasks[p]["status"] == "open" for p in ("google", "linkedin", "meta", "openai"))
    assert "campaign shut" in tasks["google"]["title"] and "campaign running" in tasks["linkedin"]["title"]
    page = client.get(f"/requests/{rid}").text
    assert "Tasks to do by hand" in page and "540 days" in page


def test_cannot_close_while_tasks_open(client):
    rid = _erased(client)
    r = client.post(f"/requests/{rid}/close", follow_redirects=False)
    assert "error=" in r.headers["location"] and "manual+task" in r.headers["location"].replace("%20", "+")
    assert db.get_request(db.connect(), int(rid))["status"] == "erased"
    finish_ad_tasks(client, rid)
    client.post(f"/requests/{rid}/close")
    assert db.get_request(db.connect(), int(rid))["status"] == "closed"
    rep = client.get(f"/requests/{rid}/report.md").text
    assert "Ad platforms (tracked manual tasks)" in rep and "meera" in rep


def test_recording_a_task_needs_a_person_and_a_note_without_emails(client):
    rid = _erased(client)
    conn = db.connect()
    g = next(t for t in ad_audiences.tasks(conn, int(rid)) if t["platform"] == "google")
    for who, note in [("", "removed from the list"), ("automation", "removed from the list"), ("meera", "done"),
                      ("meera", "removed asha.rao@example.com from the list")]:
        r = client.post(f"/requests/{rid}/tasks/{g['id']}", data={"done_by": who, "note": note}, follow_redirects=False)
        assert "error=" in r.headers["location"], (who, note)
    r = client.post(f"/requests/{rid}/tasks/{g['id']}", data={"done_by": "meera", "note": "Facets runs no Google ads",
                                                            "outcome": "not_applicable"}, follow_redirects=False)
    assert "error=" not in r.headers["location"]
    assert next(t for t in ad_audiences.tasks(db.connect(), int(rid)) if t["platform"] == "google")["status"] == "not_applicable"
    r = client.post(f"/requests/{rid}/tasks/{g['id']}", data={"done_by": "meera", "note": "again, to be sure"}, follow_redirects=False)
    assert "error=" in r.headers["location"]   # already recorded


def test_platform_task_waits_for_the_source_step(client):
    """A store with no list support (e.g. live HubSpot today) leaves the source step open: platforms must wait for it."""
    conn = db.connect()
    rid = db.create_request(conn, "x@example.com", None, "dashboard", "erasure", "test")
    items = [{"include_item": 1, "action": "hold", "store": "hubspot", "pointer": "hubspot:contact/9"}]
    ad_audiences.handle_sources(conn, rid, items, {"hubspot": object()})
    conn.commit()
    t = {t["platform"]: t for t in ad_audiences.tasks(conn, rid)}
    assert t["hubspot_source"]["status"] == "open" and t["meta"]["in_source"] == "unknown"
    import pytest
    with pytest.raises(ad_audiences.TaskError, match="source lists first"):
        ad_audiences.complete(conn, t["meta"]["id"], "meera", "removed from the audience")
    ad_audiences.complete(conn, t["hubspot_source"]["id"], "meera", "removed from both ad-sync lists by hand")
    ad_audiences.complete(conn, t["meta"]["id"], "meera", "removed from the audience")
    assert ad_audiences.open_count(conn, rid) == 3


def test_running_erase_preparation_twice_does_not_duplicate_tasks(client):
    rid = _erased(client)
    conn = db.connect()
    items = conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    ad_audiences.handle_sources(conn, int(rid), items, {c.name: c for c in ALL_CONNECTORS})
    assert len(ad_audiences.tasks(conn, int(rid))) == 5


def test_company_lists_only_is_the_light_answer_and_needs_no_source_step(client):
    """Facets' ad audiences are static company lists: the usual outcome needs only a short note, even when the HubSpot
    source step is still open (a store that cannot remove list memberships). Removing a person from a contact-based list
    still needs the source step first."""
    conn = db.connect()
    rid = db.create_request(conn, "x@example.com", None, "dashboard", "erasure", "test")
    items = [{"include_item": 1, "action": "hold", "store": "hubspot", "pointer": "hubspot:contact/9"}]
    ad_audiences.handle_sources(conn, rid, items, {"hubspot": object()})
    t = {t["platform"]: t for t in ad_audiences.tasks(conn, rid)}
    assert t["hubspot_source"]["status"] == "open"
    import pytest
    with pytest.raises(ad_audiences.TaskError, match="source lists first"):
        ad_audiences.complete(conn, t["linkedin"]["id"], "meera", "removed the person from a contact list", "done")
    for p in ("google", "linkedin", "meta", "openai"):
        ad_audiences.complete(conn, t[p]["id"], "meera", "checked: only company lists, no names or emails", "company_lists_only")
    ad_audiences.complete(conn, t["hubspot_source"]["id"], "meera", "checked: only static company lists", "company_lists_only")
    assert ad_audiences.open_count(conn, rid) == 0
    rid2 = db.create_request(conn, "y@example.com", None, "dashboard", "erasure", "test")
    ad_audiences.handle_sources(conn, rid2, items, {"hubspot": object()})
    t2 = {t["platform"]: t for t in ad_audiences.tasks(conn, rid2)}
    with pytest.raises(ad_audiences.TaskError, match="outcome"):
        ad_audiences.complete(conn, t2["meta"]["id"], "meera", "again please, thanks", "skipped")


def test_ad_tasks_are_off_by_default_and_never_block_closing(client, monkeypatch):
    """Closed for now: company-level lists only. An erasure opens no ad tasks, and old open ones do not block closing."""
    monkeypatch.delenv("ERASURE_DESK_AD_TASKS", raising=False)
    assert not ad_audiences.enabled()
    rid = discovered(client)
    assert "error=" not in approve(client, rid)
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    assert conn.execute("SELECT COUNT(*) FROM manual_tasks WHERE request_id = ? AND platform IN "
                        "('google','linkedin','meta','openai','hubspot_source')", (rid,)).fetchone()[0] == 0
    page = client.get(f"/requests/{rid}").text
    assert "Company lists only" not in page and "LinkedIn" not in page
    # an older request that still has an open ad task can close
    conn.execute("INSERT INTO manual_tasks (request_id, platform, title, status, created_at) VALUES (?,?,?,?,?)",
                 (int(rid), "meta", "Meta Ads Manager: check", "open", db.now()))
    conn.commit()
    assert ad_audiences.open_count(conn, int(rid)) == 0
    assert "error=" not in client.post(f"/requests/{rid}/close", follow_redirects=False).headers["location"]
    assert "Closed for now" in client.get("/data-map").text
