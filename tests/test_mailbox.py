from app import db, mailbox
from app.connectors import ALL_CONNECTORS
from app.intake import inspect_email


def fresh():
    for c in ALL_CONNECTORS:
        c.reset()


def by_email(conn):
    return {r["email"]: r for r in conn.execute("SELECT * FROM requests")}


def test_inspect_email_flags():
    raw = open("mock_data/inbox/03-lawyer.eml").read()
    i = inspect_email(raw)
    assert i["third_party"] and i["other_emails"] == ["chen.li@example.net"] and i["authenticated"]
    assert not inspect_email(open("mock_data/inbox/02-ben-spoofed.eml").read())["authenticated"]
    assert inspect_email(open("mock_data/inbox/04-autoreply.eml").read())["is_auto"]


def test_whole_inbox_is_prepared_automatically_but_nothing_is_deleted(client):
    fresh()
    counts = mailbox.poll_once()
    assert counts == {"awaiting_approval": 1, "needs_attention": 5, "ignored_auto_or_no_sender": 1}
    conn = db.connect()
    r = by_email(conn)

    asha = r["asha.rao@example.com"]       # clear, authenticated erasure: fully prepared, then it WAITS
    assert asha["status"] == "discovered" and "ready for your approval" in asha["needs_attention"]
    assert "8 to hold" in asha["needs_attention"] and "7 to delete" in asha["needs_attention"] and "uncertain" not in asha["needs_attention"]
    assert len(ALL_CONNECTORS[0].discover("asha.rao@example.com")) == 4        # nothing deleted
    actions = {e["action"] for e in conn.execute("SELECT action FROM audit_events WHERE request_id = ?", (asha["id"],))}
    assert "erasure_approved" not in actions and "erase_ran" not in actions

    assert "authenticate" in r["ben.cole@example.org"]["needs_attention"]    # spoof check
    assert r["ben.cole@example.org"]["status"] == "received"                  # nothing was searched
    assert "behalf" in r["pat@lawfirm.example"]["needs_attention"]
    assert len(ALL_CONNECTORS[0].discover("chen.li@example.net")) == 2        # Chen's data untouched
    assert "report page" in r["dina.shah@example.com"]["needs_attention"]    # access request: list ready
    assert "nothing found" in r["zed@example.com"]["needs_attention"]
    assert "clearly ask" in r["eli.moss@example.io"]["needs_attention"]
    fresh()


def test_human_approval_finishes_what_the_mailbox_prepared(client):
    from tests.conftest import approve
    fresh()
    mailbox.poll_once()
    asha = by_email(db.connect())["asha.rao@example.com"]
    assert "error=" not in approve(client, asha["id"])
    client.post(f"/requests/{asha['id']}/erase")
    from tests.conftest import finish_ad_tasks
    finish_ad_tasks(client, asha["id"])
    client.post(f"/requests/{asha['id']}/close")
    conn = db.connect()
    assert db.get_request(conn, asha["id"])["status"] == "closed"
    assert ALL_CONNECTORS[0].discover("asha.rao@example.com") == []
    assert conn.execute("SELECT COUNT(*) FROM holds WHERE status = 'held'").fetchone()[0] == 8
    fresh()


def test_polling_twice_does_nothing_new(client):
    fresh()
    mailbox.poll_once()
    conn = db.connect()
    n = conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
    assert mailbox.poll_once() == {"duplicate": 7}
    assert db.connect().execute("SELECT COUNT(*) FROM requests").fetchone()[0] == n
    fresh()


def test_imap_source_is_read_only(client):
    calls = []

    class FakeImap:
        def __init__(self, host): calls.append("connect")
        def login(self, u, p): calls.append("login")
        def select(self, folder, readonly=False): calls.append(("select", readonly))
        def search(self, *a): return "OK", [b"1"]
        def fetch(self, num, spec):
            calls.append(("fetch", spec))
            return "OK", [(b"1", open("mock_data/inbox/06-unknown-person.eml", "rb").read())]
        def logout(self): calls.append("logout")

    src = mailbox.ImapInbox("imap.example", "dpo@facets.cloud", "pw", imap_cls=FakeImap)
    counts = mailbox.poll_once(source=src)
    assert counts == {"needs_attention": 1}
    assert ("select", True) in calls and ("fetch", "(BODY.PEEK[])") in calls   # nothing marked as read


def test_pages_render(client):
    fresh()
    client.post("/mailbox/poll")
    home = client.get("/").text
    assert home.count("needs a person</span>") == 6
    rid = db.connect().execute("SELECT id FROM requests WHERE email = 'asha.rao@example.com'").fetchone()[0]
    rep = client.get(f"/requests/{rid}/report").text
    assert "processing_log" in rep
    fresh()
