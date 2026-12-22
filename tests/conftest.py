import pytest
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def _no_name_page(monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_REQUIRE_NAME", "0")   # tests/test_audit.py turns it back on to cover it


@pytest.fixture
def client(tmp_path, monkeypatch):
    """App client with a throwaway database and fresh throwaway copies of all mock data."""
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "test.db"))
    from app.connectors import ALL_CONNECTORS
    for c in ALL_CONNECTORS:
        if hasattr(c, "state"):
            monkeypatch.setattr(c, "state", tmp_path / f"{c.name}_state.json")
        if c.name == "praxis":
            c.reset()
    monkeypatch.setattr("app.main.OPERATOR", "harsh")
    from app.main import app
    yield TestClient(app)
    for c in ALL_CONNECTORS:
        if c.name == "praxis":
            c.reset()


def new_request(client, **data):
    r = client.post("/requests", data=data, follow_redirects=False)
    return r.headers["location"].rsplit("/", 1)[1]


def discovered(client, email="asha.rao@example.com", request_type="erasure"):
    """A request that has been verified and searched, ready for the human's final approval."""
    rid = new_request(client, email=email, request_type=request_type)
    client.post(f"/requests/{rid}/verify", data={"method": "replied from the same address"})
    client.post(f"/requests/{rid}/discover")
    return rid


def approve(client, rid, approver="priya", email=None, ids=None, count=None):
    """The final click. By default ticks exactly what discovery pre-ticked (high-confidence records)."""
    from app import db
    conn = db.connect()
    req = db.get_request(conn, int(rid))
    if ids is None:
        ids = [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND confidence != 'low'", (rid,))]
    r = client.post(f"/requests/{rid}/approve", data={
        "approver": approver, "typed_email": email if email is not None else req["email"],
        "confirm_count": str(len(ids) if count is None else count), "include": [str(i) for i in ids]},
        follow_redirects=False)
    return r.headers["location"]


def finish_ad_tasks(client, rid, who="meera"):
    """Records every open ad platform task for a request, as the marketing owner would after doing it by hand."""
    from app import ad_audiences, db
    conn = db.connect()
    for t in ad_audiences.tasks(conn, int(rid)):
        if t["status"] == "open":
            client.post(f"/requests/{rid}/tasks/{t['id']}", data={"done_by": who, "note": "removed from the audience, size checked"})


def assert_every_held_item_is_tracked(conn, rid=None):
    """No held record may be forgotten: every item that ended 'held' is in the holds table with a date, so the timer
    deletes it (or raises a manual task) when it falls due."""
    q = "SELECT * FROM manifest_items WHERE result IN ('held', 'vaulted')" + (" AND request_id = ?" if rid else "")
    items = conn.execute(q, (rid,) if rid else ()).fetchall()
    holds = {(h["request_id"], h["pointer"]): h for h in conn.execute("SELECT * FROM holds")}
    missing = [i["pointer"] for i in items if (i["request_id"], i["pointer"]) not in holds]
    assert not missing, f"held but not in the holds table: {missing}"
    assert all(holds[(i["request_id"], i["pointer"])]["hold_until"] for i in items)
    return len(items)
