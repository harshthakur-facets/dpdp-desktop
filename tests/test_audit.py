"""The audit trail: page, filters, CSV export, timeline, tamper check and masking."""

import csv
import io
import sqlite3

from tests.conftest import approve, discovered, finish_ad_tasks

SECRETS = ("asha.rao@example.com", "asha rao", "98765 43210", "9876543210")


def _finished(client):
    rid = discovered(client)
    client.get(f"/requests/{rid}")
    assert "error=" in approve(client, rid, approver="harsh")   # refused: the preparer cannot approve
    assert "error=" not in approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    finish_ad_tasks(client, rid)
    client.post(f"/requests/{rid}/close")
    return rid


def _csv(client, query=""):
    r = client.get("/audit.csv" + query)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    return list(csv.DictReader(io.StringIO(r.text)))


def test_page_says_what_who_where_how_and_result(client):
    rid = _finished(client)
    page = client.get("/audit?view=table").text
    for words in ("Log intact", "Erasure approved", "Approver", "priya", "Contact card", "HubSpot",
                  "Moved to the vault", "Matched:", "Plan: Hold", "Identity:", "Approval refused", "Request closed"):
        assert words in page, words
    rows = _csv(client, f"?request={rid}")
    assert int(rows[0]["entry"]) > int(rows[-1]["entry"])   # newest first
    redacted = next(r for r in rows if r["result"] == "Redacted" and r["store"] == "HubSpot")
    assert redacted["what"] == "Note" and redacted["store"] == "HubSpot" and redacted["approver"] == "priya"
    assert "Plan: Redact" in redacted["how"] and redacted["record_id"] == "n2" and len(redacted["chain_hash"]) == 64


def test_filters(client):
    rid = _finished(client)
    other = discovered(client, "chen.li@example.net")
    assert {r["request"] for r in _csv(client, f"?request={other}")} == {str(other)}
    assert {r["store"] for r in _csv(client, "?store=hubspot")} == {"HubSpot"}
    assert {r["action"] for r in _csv(client, "?action=erasure_approved")} == {"Erasure approved"}
    assert {r["request"] for r in _csv(client, "?approver=priya")} == {str(rid)}
    from app import audit_view, db
    conn = db.connect()
    key = audit_view.person_key(db.get_request(conn, other))
    assert {r["request"] for r in _csv(client, f"?person={key}")} == {str(other)}
    assert "Nothing matches" in client.get("/audit?request=999").text


def test_personal_data_and_secrets_are_masked(client):
    rid = discovered(client)
    from app import db
    conn = db.connect()
    db.audit(conn, rid, "priya@corp.example", "attention_cleared",
             {"note": "Asha Rao rang from +91 98765 43210, wrote from asha.rao@example.com, key sk-live-abcdefghijklmnop1234"})
    db.audit(conn, rid, "priya", "record_viewed", {"pointer": "hubspot:contact/asha.rao@example.com", "found": True})
    conn.commit()
    for text in (client.get("/audit").text, client.get("/audit.csv").text):
        low = text.lower()
        for secret in ("98765 43210", "9876543210", "asha rao rang", "sk-live-abcdefghijklmnop1234"):
            assert secret not in low, secret
        assert "[their details]" in low and "priya@corp.example" in low and "from asha.rao@example.com" in low


def test_csv_cells_cannot_run_as_formulas(client):
    rid = discovered(client)
    from app import db
    conn = db.connect()
    db.audit(conn, rid, "=HYPERLINK(1)", "attention_cleared")
    conn.commit()
    assert _csv(client)[0]["done_by"] == "'=HYPERLINK(1)"


def test_timeline_shows_each_milestone_and_refusals(client):
    rid = _finished(client)
    from app import audit_view, db
    t = audit_view.timeline(db.connect(), rid)
    assert [s["label"] for s in t["stages"] if s["entry"]] == [
        "Received", "Searched", "Plan shown", "Approved", "Erased", "Re-checked", "Closed"]
    assert any(e["action"] == "approval_refused" for e in t["problems"])
    page = client.get(f"/requests/{rid}").text
    assert "Refusals and errors" in page and "Plan shown" in page
    waiting = discovered(client, "chen.li@example.net")
    def shown():
        return sum(e["action"] == "plan_shown" for e in audit_view.timeline(db.connect(), waiting)["entries"])

    client.get(f"/requests/{waiting}")
    once = shown()
    client.get(f"/requests/{waiting}")
    assert once and shown() == once   # looking again does not add another entry


def test_a_refused_step_is_logged(client):
    rid = discovered(client)
    assert "error=" in client.post(f"/requests/{rid}/close", follow_redirects=False).headers["location"]
    from app import audit_view, db
    assert any(e["action"] == "step_refused" for e in audit_view.timeline(db.connect(), rid)["problems"])


def _raw(sql, *args):
    """Someone with the database file, getting past the triggers."""
    from app import db
    conn = sqlite3.connect(db.DB_PATH)
    for name in ("audit_no_update", "audit_no_delete", "chain_no_update", "chain_no_delete"):
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    conn.execute(sql, args)
    conn.commit()
    conn.close()


def test_tamper_check_finds_edits_removals_and_inserts(client):
    import pytest
    from app import db
    rid = discovered(client)
    conn = db.connect()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE audit_chain SET hash = ''")
    conn.close()   # the refused write would otherwise keep the database locked
    assert db.check_audit_log(db.connect())["ok"]
    _raw("INSERT INTO audit_events (request_id, at, actor, action) VALUES (?, ?, 'x', 'request_closed')", rid, db.now())
    assert "added outside the desk" in db.check_audit_log(db.connect())["problem"]
    _raw("DELETE FROM audit_events WHERE actor = 'x'")
    assert db.check_audit_log(db.connect())["ok"]
    _raw("UPDATE audit_events SET actor = 'someone else' WHERE id = 2")
    assert "entry 2" in db.check_audit_log(db.connect())["problem"]
    assert "the tamper check failed" in client.get("/audit").text
    _raw("DELETE FROM audit_events WHERE id = 2")
    assert "removed" in db.check_audit_log(db.connect())["problem"]


def test_an_older_log_is_sealed_once_and_says_so(client):
    from app import db
    discovered(client)
    conn = sqlite3.connect(db.DB_PATH)
    conn.execute("DROP TABLE audit_chain")
    conn.commit()
    conn.close()
    check = db.check_audit_log(db.connect())
    assert check["ok"]
    assert db.connect().execute("SELECT COUNT(*) FROM audit_events WHERE action = 'log_sealed'").fetchone()[0] == 1


def test_needs_action_says_what_to_do_next(client):
    from app import audit_view, db
    rid = discovered(client)
    waiting = [t for t in audit_view.todo(db.connect()) if t["url"] == f"/requests/{rid}"]
    assert waiting and waiting[0]["button"] == "Review the plan" and "days left" in waiting[0]["text"]
    assert "Needs action" in client.get("/audit").text
    approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    finish_ad_tasks(client, rid)
    assert any(t["button"] == "Close the request" for t in audit_view.todo(db.connect()))
    client.post(f"/requests/{rid}/close")
    assert not [t for t in audit_view.todo(db.connect()) if t["title"].startswith(f"Request {rid} ")]


def test_each_request_is_a_row_of_columns_that_opens_to_every_detail(client):
    _finished(client)
    page = client.get("/audit").text
    for words in ("Email", "Action taken", "Raised by", "Approval", "asha.rao@example.com", "Approved", "priya",
                  "What was done", "What data, from where", "Performed by", "Date and time", "Triggered by", "HubSpot",
                  "Contact card"):
        assert words in page, words
    table = client.get("/audit?view=table").text
    assert "Fingerprint" in table and table.count("<details class=\"entry") > 10


def test_tamper_check_catches_a_log_cut_short(client):
    from app import db
    discovered(client)
    assert db.check_audit_log(db.connect())["ok"]
    _raw("DELETE FROM audit_events WHERE id = (SELECT MAX(id) FROM audit_events)")
    _raw("DELETE FROM audit_chain WHERE event_id = (SELECT MAX(event_id) FROM audit_chain)")
    assert "cut short" in db.check_audit_log(db.connect())["problem"]


def test_printable_report_is_masked(client):
    rid = discovered(client)
    from app import db
    conn = db.connect()
    db.audit(conn, rid, "priya", "attention_cleared", {"note": "Asha Rao called from +91 98765 43210"})
    conn.commit()
    for text in (client.get(f"/requests/{rid}/report").text, client.get(f"/requests/{rid}/report.md").text):
        steps = text.split("Steps taken")[1].lower()
        assert "98765 43210" not in steps and "asha rao" not in steps and "[their details]" in steps


def test_every_step_carries_the_name_given_to_the_desk(client, monkeypatch):
    from app import audit_view, db
    monkeypatch.setattr("app.main.OPERATOR", "operator")
    monkeypatch.setenv("ERASURE_DESK_REQUIRE_NAME", "1")
    assert client.get("/audit", follow_redirects=False).headers["location"].startswith("/who")
    r = client.post("/requests", data={"email": "asha.rao@example.com", "request_type": "erasure"}, follow_redirects=False)
    assert r.headers["location"].startswith("/who") and not db.connect().execute("SELECT 1 FROM requests").fetchone()
    assert "error=1" in client.post("/who", data={"name": "operator"}, follow_redirects=False).headers["location"]
    assert client.post("/who", data={"name": "Meera Iyer", "next": "//evil.example"},
                       follow_redirects=False).headers["location"] == "/"
    rid = discovered(client)
    client.get(f"/requests/{rid}")
    approve(client, rid, approver="meera iyer")
    entries = audit_view.timeline(db.connect(), rid)["entries"]
    assert {e["who"].casefold() for e in entries} <= {"meera iyer"}
    approved = next(e for e in entries if e["action"] == "erasure_approved")
    assert "same person opened and approved" in approved["how"].lower()
    approve(client, rid, approver="priya")   # refused now, but the typed name and the keyboard are both kept
    last = audit_view.timeline(db.connect(), rid)["entries"][-1]
    assert last["who"] == "priya" and "At the keyboard: Meera Iyer" in last["how"]
    assert "Meera Iyer" in client.get("/audit?view=table").text


def test_every_entry_says_who_whose_why_what_triggered_it_and_when(client):
    rid = _finished(client)
    for r in _csv(client, f"?request={rid}"):
        assert r["person"] == "asha.rao@example.com" and r["done_by"] and r["reason"] and r["time_utc"], r
        assert r["triggered_by"], r


def test_records_of_an_earlier_erase_are_added_once_and_marked(client):
    from app import audit_view, db
    rid = _finished(client)
    conn = db.connect()
    before = [e for e in audit_view.rows(conn, request=rid) if e["action"] == "record_handled"]
    assert before and audit_view.add_missing_records(conn) == 0
    for name in ("audit_no_delete", "chain_no_delete"):
        conn.execute(f"DROP TRIGGER {name}")
    gone = before[0]["id"]   # pretend this one was never written
    conn.execute("DELETE FROM audit_events WHERE id = ?", (gone,))
    conn.execute("DELETE FROM audit_chain WHERE event_id = ?", (gone,))
    conn.commit()
    assert audit_view.add_missing_records(conn) == 1 and audit_view.add_missing_records(conn) == 0
    late = next(e for e in audit_view.rows(conn, request=rid) if e["written"])
    assert late["who"] == "priya (by approving)" and "Added to the log afterwards" in late["how"] and late["reason"]
