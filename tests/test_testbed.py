"""The test bed end to end: lots of messy fake people, and proof that only the requester's records change."""

from datetime import date, timedelta

import pytest

from app import matching
from testbed import verify as V
from testbed.generate import build
from testbed.run import run


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    root = tmp_path_factory.mktemp("tb")
    import app.db as db
    old = db.DB_PATH
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("app.erasure.MIN_REASON", 15)   # the written note switched on: the test bed checks that guardrail too
        res = run(root / "data", root / "work", root / "out", say=lambda *_: None)
    db.DB_PATH = old
    res["root"] = root
    return res


def test_every_check_passes(result):
    assert not result["failed"], [f"{n}: {d}" for ok, n, d in result["failed"]]
    assert len(result["checks"]) >= 50


def test_reports_written_one_per_request(result):
    names = [p.name for p in (result["root"] / "out").glob("report-*.md")]
    assert len(names) == 23 and (result["root"] / "out" / "SUMMARY.md").exists()


def test_report_has_dates_and_no_values(result):
    txt = next((result["root"] / "out").glob("report-01-*.md")).read_text()
    assert "Delete on" in txt and "Redacted" in txt and "Days left" in txt
    assert "pilot budget" not in txt and "Debug ingress" not in txt  # pointers and counts only, never record content


def test_scenario_is_deterministic(tmp_path):
    a = build(tmp_path / "a", date(2026, 12, 18))
    b = build(tmp_path / "b", date(2026, 12, 18))
    assert a == b
    assert (tmp_path / "a" / "hubspot.json").read_text() == (tmp_path / "b" / "hubspot.json").read_text()


def test_answer_key_dates_use_plain_numbers(tmp_path):
    cases = build(tmp_path, date(2026, 12, 18))
    asha = next(p for p in cases["personas"] if p["key"] == "asha")
    untils = {f["until"] for f in asha["owned"].values() if f["kind"] == "hold"}
    assert "2026-12-18" in untils                     # records older than a year are due today
    assert any(u > "2033-01-01" for u in untils)       # a recent invoice is kept for 8 years


def test_testbed_refuses_when_connected(monkeypatch, tmp_path):
    from testbed.run import prepare
    monkeypatch.setenv("HUBSPOT_ACCESS_TOKEN", "x")
    with pytest.raises(SystemExit):
        prepare(tmp_path / "d", tmp_path / "w")


@pytest.mark.parametrize("cand,req,rel", [
    ("ASHA.RAO@Example.com", "asha.rao@example.com", "exact"),
    (" asha.rao@example.com ", "asha.rao@example.com", "exact"),
    ("asha.rao+news@example.com", "asha.rao@example.com", "plus"),
    ("asha.rao@example.com", "asha.rao+dpo@example.com", "plus"),
    ("masha.rao@example.com", "asha.rao@example.com", None),
    ("asha.rao1@example.com", "asha.rao@example.com", None),
    ("asha.rao@other.example", "asha.rao@example.com", None),
])
def test_email_relation(cand, req, rel):
    assert matching.email_relation(cand, req) == rel


def test_look_alike_address_is_not_a_mention():
    assert matching.mentions("cc masha.rao@example.com", "asha.rao@example.com") is False
    assert matching.mentions("cc asha.rao@example.com.", "asha.rao@example.com") is True
    assert matching.mentions("cc asha.rao@example.com.au", "asha.rao@example.com") is False
    assert matching.redact_text("masha.rao@example.com and asha.rao@example.com", "asha.rao@example.com") == \
        "masha.rao@example.com and [redacted]"


@pytest.mark.parametrize("written", ["+91 98000 11004", "98000-11004", "9800011004", "(98000) 11004", "+91-98000-11004"])
def test_phone_found_however_written(written):
    assert matching.mentions(f"call {written} later", phone="+91 98000 11004")
    assert matching.redact_text(f"call {written} later", phone="+91 98000 11004") == "call [redacted] later"


def test_phone_pattern_ignores_other_numbers_and_short_strings():
    assert not matching.mentions("order 98000111004 shipped", phone="98000 11004")   # longer number containing it
    assert matching.phone_pattern("12345") is None


def test_tricky_emails(tmp_path):
    from app.intake import inspect_email
    data = build(tmp_path, date(2026, 12, 18))
    mails = {m["file"]: (tmp_path / "inbox" / f"{m['file']}.eml").read_text() for m in data["mails"]}
    assert inspect_email(mails["01-asha-upper"])["email"] == "asha.rao@example.com"
    assert inspect_email(mails["04-chitra"])["phone"]
    assert inspect_email(mails["05-lawyer"])["third_party"]
    assert not inspect_email(mails["06-spoofed"])["authenticated"]
    assert inspect_email(mails["07-esha"])["other_emails"] == ["esha.roy@corp.example"]
    assert inspect_email(mails["11-auto"])["is_auto"]
    html = inspect_email(mails["14-isha-html"])
    assert html["request_type"] == "erasure" and "<" not in html["email"]


def test_testbed_passes_with_minimal_held_copies(tmp_path, monkeypatch):
    monkeypatch.setattr("app.erasure.MIN_REASON", 15)   # the written note switched on
    monkeypatch.setenv("ERASURE_DESK_HELD_COPY", "minimal")
    import app.db as db
    old = db.DB_PATH
    res = run(tmp_path / "data", tmp_path / "work", tmp_path / "out", say=lambda *_: None)
    db.DB_PATH = old
    assert not res["failed"], [f"{n}: {d}" for ok, n, d in res["failed"]]
    assert any("minimal held copies" in n for ok, n, d in res["checks"])
