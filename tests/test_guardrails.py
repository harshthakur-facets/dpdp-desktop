"""Guardrails: each one refuses rather than guesses."""

from datetime import date

import pytest

from app import db, erasure, holds, matching
from app.discovery import run_discovery
from app.jump import run as jump_run
from tests.test_jump import Fake, person


def _request(conn, email="asha.rao@example.com", **kw):
    rid = db.create_request(conn, email, kw.get("phone"), "dashboard", "erasure", "preparer")
    erasure.verify_identity(conn, rid, "preparer", "test")
    run_discovery(conn, rid, "preparer")
    return rid


def _ids(conn, rid, low=False):
    return [r["id"] for r in conn.execute("SELECT id FROM manifest_items WHERE request_id = ? AND (include_item = 1 OR ?)", (rid, 1 if low else 0))]


def test_strong_plan_needs_no_extra_proof(client):
    conn = db.connect()
    rid = _request(conn)
    ids = _ids(conn, rid)
    assert erasure.guard_status(conn, rid)["weak_identity"] is False
    erasure.approve(conn, rid, "priya", "preparer", "asha.rao@example.com", ids, len(ids))


def test_uncertain_plan_needs_a_written_reason(client, monkeypatch):
    monkeypatch.setattr("app.erasure.MIN_REASON", 15)   # the written note switched on
    conn = db.connect()
    rid = db.create_request(conn, "unknown@example.com", "+1 (415) 555-0103", "dashboard", "erasure", "preparer")
    erasure.verify_identity(conn, rid, "preparer", "test")
    run_discovery(conn, rid, "preparer")
    ids = _ids(conn, rid, low=True)
    assert erasure.guard_status(conn, rid)["weak_identity"] is True
    with pytest.raises(erasure.StepError, match="say how you checked"):
        erasure.approve(conn, rid, "priya", "preparer", "unknown@example.com", ids, len(ids))
    with pytest.raises(erasure.StepError, match="say how you checked"):
        erasure.approve(conn, rid, "priya", "preparer", "unknown@example.com", ids, len(ids), reason="ok")
    erasure.approve(conn, rid, "priya", "preparer", "unknown@example.com", ids, len(ids), reason="called the number on file and checked ID")
    ev = conn.execute("SELECT detail FROM audit_events WHERE action = 'erasure_approved'").fetchone()["detail"]
    assert "called the number" in ev and '"weak_identity": true' in ev


def test_search_gaps_must_be_acknowledged(client):
    conn = db.connect()
    rid = _request(conn)
    db.audit(conn, rid, "x", "jump_ran", {"capped": True, "too_common": 2, "too_short": 0, "not_followed": 0})
    conn.commit()
    ids = _ids(conn, rid)
    g = erasure.guard_status(conn, rid)
    assert len(g["gaps"]) == 2
    with pytest.raises(erasure.StepError, match="gaps"):
        erasure.approve(conn, rid, "priya", "preparer", "asha.rao@example.com", ids, len(ids))
    erasure.approve(conn, rid, "priya", "preparer", "asha.rao@example.com", ids, len(ids), ack_gaps=True)


def test_bulk_needs_a_second_different_approver(client, monkeypatch):
    conn = db.connect()
    rid = _request(conn)
    ids = _ids(conn, rid)
    monkeypatch.setattr(erasure, "BULK_LIMIT", 1)
    for bad in ("", "priya", "preparer", "mailbox-bot"):
        with pytest.raises(erasure.StepError, match="second approver"):
            erasure.approve(conn, rid, "priya", "preparer", "asha.rao@example.com", ids, len(ids), second_approver=bad)
    erasure.approve(conn, rid, "priya", "preparer", "asha.rao@example.com", ids, len(ids), second_approver="dev")


def test_review_page_shows_the_warnings(client):
    from tests.conftest import discovered
    rid = discovered(client, "unknown@example.com")  # finds nothing: no form
    conn = db.connect()
    rid2 = db.create_request(conn, "unknown@example.com", "+1 (415) 555-0103", "dashboard", "erasure", "preparer")
    client.post(f"/requests/{rid2}/verify", data={"method": "test"})
    client.post(f"/requests/{rid2}/discover")
    page = client.get(f"/requests/{rid2}").text
    assert "may not be theirs" in page and "a second approver" in page


def test_name_left_in_redacted_text_is_flagged(client):
    from tests.conftest import approve, discovered
    rid = discovered(client)
    approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    notes = conn.execute("SELECT pointer, note FROM manifest_items WHERE request_id = ? AND note IS NOT NULL", (rid,)).fetchall()
    assert [n["pointer"] for n in notes] == ["clickup:comments/c2"]        # 'Asha ([redacted]) prefers mornings.'
    assert "may still contain the person's name" in db.get_request(conn, rid)["needs_attention"]


def test_frozen_hold_is_not_deleted_until_a_vault_approver_releases_it(client, monkeypatch):
    from tests.conftest import approve, discovered
    rid = discovered(client)
    approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    h = conn.execute("SELECT * FROM holds WHERE store = 'hubspot' LIMIT 1").fetchone()
    with pytest.raises(ValueError):
        holds.freeze(conn, h["id"], "short", "counsel")
    holds.freeze(conn, h["id"], "customer dispute 2027-03", "counsel")
    far = date(2040, 1, 1)
    out = holds.run_due(conn, today=far)
    assert out["frozen"] == 1 and conn.execute("SELECT status FROM holds WHERE id = ?", (h["id"],)).fetchone()["status"] == "held"
    with pytest.raises(ValueError):
        holds.unfreeze(conn, h["id"], "priya", "dispute closed")
    monkeypatch.setenv("ERASURE_DESK_VAULT_APPROVERS", "counsel-lead")
    holds.unfreeze(conn, h["id"], "counsel-lead", "dispute closed")
    holds.run_due(conn, today=far)
    assert conn.execute("SELECT status FROM holds WHERE id = ?", (h["id"],)).fetchone()["status"] == "deleted"


def test_due_soon_lists_holds_about_to_expire(client):
    from tests.conftest import approve, discovered
    rid = discovered(client)
    approve(client, rid, approver="priya")
    client.post(f"/requests/{rid}/erase")
    conn = db.connect()
    assert holds.due_soon(conn) == []
    assert len(holds.due_soon(conn, today=date(2099, 1, 1))) > 0


@pytest.mark.parametrize("a,b,rel", [
    ("n.isha.patel@gmail.com", "nisha.patel@gmail.com", "exact"),
    ("nisha.patel@googlemail.com", "Nisha.Patel@gmail.com", "exact"),
    ("nisha.patel+x@gmail.com", "n.isha.patel@gmail.com", "plus"),
    ("a.b@example.com", "ab@example.com", None),        # dots only count for Gmail
    ("nish.apatel2@gmail.com", "nisha.patel@gmail.com", None),
])
def test_gmail_dots(a, b, rel):
    assert matching.email_relation(a, b) == rel


def test_non_latin_names_and_addresses_match():
    a = person(1, "a@x.example", name="आशा राव", address="१२ गांधी रोड पुणे ४११००१")
    b = person(2, "b@y.example", name="आशा राव")
    r = jump_run([Fake([a, b])], [], "", ["आशा राव"], [])
    assert set(r.cands) == {"fake:rec/1", "fake:rec/2"}
    r = jump_run([Fake([a, b])], [], "", [], ["१२ गांधी रोड पुणे"])
    assert set(r.cands) == {"fake:rec/1"}


def test_hindi_email_body_is_read():
    from app.intake import parse_dpo_email
    raw = "From: A <a@x.example>\nSubject: delete\nContent-Type: text/plain; charset=utf-8\n\nPlease delete.\nName: आशा राव\n"
    assert parse_dpo_email(raw)["names"] == ["आशा राव"]


def test_settings_have_hard_limits(monkeypatch, tmp_path):
    from app import settings
    assert settings.load()["max_jumps"] == 3
    monkeypatch.setenv("ERASURE_DESK_MAX_JUMPS", "4")
    assert settings.load()["max_jumps"] == 4
    for name, bad in (("MAX_JUMPS", "0"), ("MAX_JUMPS", "99"), ("BULK_LIMIT", "0"), ("MIN_REASON", "-1"), ("MAX_PEOPLE", "x")):
        monkeypatch.setenv(f"ERASURE_DESK_{name}", bad)
        with pytest.raises(settings.SettingsError):
            settings.load()
        monkeypatch.delenv(f"ERASURE_DESK_{name}")
    f = tmp_path / "s.json"
    f.write_text('{"max_candidates": 300, "nonsense": 1}')
    monkeypatch.setenv("ERASURE_DESK_SETTINGS_FILE", str(f))
    with pytest.raises(settings.SettingsError, match="unknown"):
        settings.load()
    f.write_text('{"max_candidates": 300}')
    assert settings.load()["max_candidates"] == 300


def test_held_copy_mode_is_validated(monkeypatch):
    from app import minimise
    assert minimise.mode() == "full"
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "minimal")
    assert minimise.mode() == "minimal"
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "half")
    with pytest.raises(ValueError):
        minimise.mode()


def test_minimal_copy_cuts_personal_fields_and_keeps_invoices(monkeypatch):
    from app import minimise
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "minimal")
    c = {"id": "1", "email": "a@x.example", "firstname": "A", "phone": "123", "restricted": True, "last_activity": "2026-01-01"}
    out = minimise.reduce("hubspot", "contacts", c)
    assert set(out) == {"id", "email", "restricted", "last_activity"} and out["email"].startswith("pseud:")
    inv = {"id": "i", "email": "a@x.example", "number": "INV-1", "amount": 5}
    assert minimise.reduce("billing", "invoices", inv) is inv                  # financial record: whole
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "full")
    assert minimise.reduce("hubspot", "contacts", c) is c
