"""Mailbox autopilot: emails dropped in the inbox run end to end with no clicks."""

import pytest

from app import autopilot, db, mailbox


@pytest.fixture
def inbox(client, tmp_path, monkeypatch):
    monkeypatch.setattr(mailbox, "INBOX_DIR", tmp_path / "inbox")
    monkeypatch.delenv("ERASURE_DESK_IMAP_HOST", raising=False)
    monkeypatch.delenv("ERASURE_DESK_AUTO_APPROVE", raising=False)
    return client


def requests():
    with db.connect() as conn:
        return {r["email"]: dict(r) for r in conn.execute("SELECT * FROM requests")}


def test_verified_erasure_runs_to_closed(inbox):
    mailbox.drop_sample("01-asha-erasure.eml")
    assert autopilot.check_inbox()["requests"] == 1
    r = requests()["asha.rao@example.com"]
    assert r["status"] == "closed" and r["channel"] == "dpo_mailbox" and r["hold_reason"] is None
    with db.connect() as conn:
        actions = [e["action"] for e in conn.execute("SELECT action FROM audit_events WHERE request_id=?", (r["id"],))]
    for step in ["identity_verified", "discovery_ran", "erasure_approved", "erase_ran", "verify_passed", "request_closed"]:
        assert step in actions


def test_each_email_handled_once(inbox):
    mailbox.drop_sample("01-asha-erasure.eml")
    autopilot.check_inbox()
    assert autopilot.check_inbox()["new"] == 0
    assert len(requests()) == 1


def test_spoofed_sender_is_held(inbox):
    mailbox.drop_sample("02-ben-erasure-spoofed.eml")
    autopilot.check_inbox()
    r = requests()["ben.cole@example.org"]
    assert r["status"] == "received" and "identity not verified" in r["hold_reason"]


def test_access_request_closes(inbox):
    mailbox.drop_sample("03-chen-access.eml")
    autopilot.check_inbox()
    assert requests()["chen.li@example.net"]["status"] == "closed"


def test_unclear_is_held_and_newsletter_ignored(inbox):
    mailbox.drop_sample("04-dina-unclear.eml")
    mailbox.drop_sample("05-newsletter.eml")
    c = autopilot.check_inbox()
    assert c == {"new": 2, "requests": 1, "ignored": 1}
    assert "clearly" in requests()["dina.shah@example.com"]["hold_reason"]


def test_auto_approve_off_waits_for_human(inbox, monkeypatch):
    monkeypatch.setenv("ERASURE_DESK_AUTO_APPROVE", "0")
    mailbox.drop_sample("01-asha-erasure.eml")
    autopilot.check_inbox()
    r = requests()["asha.rao@example.com"]
    assert r["status"] == "discovered" and "human approver" in r["hold_reason"]


def test_follow_up_links_to_open_request(inbox):
    mailbox.drop_sample("02-ben-erasure-spoofed.eml")
    mailbox.drop_sample("02-ben-erasure-spoofed.eml")
    autopilot.check_inbox()
    assert len(requests()) == 1


def test_sample_button(inbox):
    r = inbox.post("/inbox/sample", data={"name": "01-asha-erasure.eml"}, follow_redirects=True)
    assert "asha.rao@example.com" in r.text and "DPO mailbox" in r.text
