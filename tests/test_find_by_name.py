"""Find a person by email, phone, name or any mix. Only an email (or an account link) ticks a record; a name or a phone on
its own finds possible matches, never ticked, so a look-alike is never erased by accident."""

import json

import pytest

from app import db
from app.connectors import ALL_CONNECTORS
from app.search_input import parse

HUB = ALL_CONNECTORS[0]


def weak(*rows):
    """Weak matches: labelled weak, and ticked like the rest until the approver unticks them."""
    return bool(rows) and all(r["confidence"] == "low" and r["include_item"] == 1 for r in rows)


def _search(client, q, kind="erasure"):
    r = client.post("/requests", data={"email": q, "request_type": kind}, follow_redirects=False)
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    rows = db.connect().execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,)).fetchall()
    return rid, {r["pointer"]: r for r in rows}


def _add_contact(**fields):
    data = HUB._load()
    data["contacts"].append({"id": fields.pop("id"), "last_activity": "2026-06-01", **fields})
    HUB.state.write_text(json.dumps(data))


def test_the_box_reads_emails_phones_and_names_in_any_mix():
    assert parse("asha.rao@example.com") == {"emails": ["asha.rao@example.com"], "phones": [], "names": [], "details": []}
    assert parse("Asha Rao, +91 98000 00101") == {"emails": [], "phones": ["+91 98000 00101"], "names": ["Asha Rao"],
                                                  "details": []}
    got = parse("david bloch 98000-00101 D.Bloch@Example.com")
    assert got == {"emails": ["d.bloch@example.com"], "phones": ["98000-00101"], "names": ["david bloch"], "details": []}
    assert parse("(415) 555-0103")["phones"] == ["(415) 555-0103"]
    assert parse("1234")["phones"] == [] and parse("")["names"] == []


def test_an_empty_search_is_refused_plainly(client):
    r = client.post("/requests", data={"email": "  ,  "}, follow_redirects=False)
    assert r.headers["location"].startswith("/?error=")
    assert "type an email, a phone number, a name or another detail" in client.get(r.headers["location"]).text


def test_a_name_finds_every_store_but_ticks_nothing(client):
    rid, found = _search(client, "Asha Rao")
    stores = {p.split(":")[0] for p in found}
    assert {"hubspot", "praxis", "smartlead", "clickup"} <= stores and "hubspot:contact/101" in found
    assert weak(*found.values())
    page = client.get(f"/requests/{rid}").text
    assert "<h1>Asha Rao</h1>" in page and "searched by name only" in page and "of these may not be theirs" in page and "Could be someone else" in page


def test_order_case_and_accents_do_not_matter(client):
    _add_contact(id="190", firstname="Benjamín", lastname="Rodríguez", email="benja.r@example.org")
    for q in ("Benjamín Rodríguez", "rodriguez benjamin", "BENJAMIN RODRIGUEZ"):
        _, found = _search(client, q)
        assert "hubspot:contact/190" in found, q


def test_a_phone_in_any_format_finds_the_person(client):
    for q in ("+91 98000 00101", "+91-98000-00101", "9800000101", "(980) 000-0101"):
        _, found = _search(client, q)
        assert "hubspot:contact/101" in found and weak(*found.values()), q


def test_a_look_alike_with_the_same_name_is_marked_weak(client):
    """A second Asha Rao, a different person (different email, phone and company)."""
    _add_contact(id="191", firstname="Asha", lastname="Rao", email="asha.rao@other-company.example", phone="+44 20 7946 0000",
                 company="Other Co")
    _, by_name = _search(client, "Asha Rao")
    assert {"hubspot:contact/101", "hubspot:contact/191"} <= set(by_name)       # both shown, so a person can tell them apart
    assert weak(by_name["hubspot:contact/101"], by_name["hubspot:contact/191"])
    _, by_email = _search(client, "asha.rao@example.com")
    assert "hubspot:contact/191" not in by_email and by_email["hubspot:contact/101"]["include_item"] == 1
    _, mixed = _search(client, "asha.rao@example.com, Asha Rao")
    assert mixed["hubspot:contact/101"]["include_item"] == 1                     # the email still decides
    assert "hubspot:contact/191" in mixed and weak(mixed["hubspot:contact/191"])


def test_approving_a_name_only_plan_needs_a_reason(client, monkeypatch):
    from app import erasure
    monkeypatch.setattr(erasure, "MIN_REASON", 15)          # ERASURE_DESK_MIN_REASON=15 makes the note required
    rid, found = _search(client, "Asha Rao")
    contact = found["hubspot:contact/101"]["id"]
    base = {"approver": "priya", "confirm": "hold", "include": [str(contact)],
            "identity_method": "called the number on file and checked the company"}
    r = client.post(f"/requests/{rid}/approve", data=base, follow_redirects=False)
    assert "error=" in r.headers["location"] and "may not be theirs" in r.headers["location"].replace("%20", " ")
    r = client.post(f"/requests/{rid}/approve", data={**base, "reason": "called the number on file, she confirmed the request"},
                    follow_redirects=False)
    assert "error=" not in r.headers["location"]
    assert db.get_request(db.connect(), rid)["status"] == "approved"


def test_a_second_email_typed_in_the_box_is_searched_as_the_same_person(client):
    _, found = _search(client, "asha.rao@example.com farid.khan@example.net")
    assert found["hubspot:contact/101"]["include_item"] == 1


# --- the real HubSpot connector against the dummy HubSpot ------------------------------------------------------------

def test_dummy_hubspot_finds_by_name_and_phone_with_a_decoy(monkeypatch, tmp_path):
    from app.discovery import run_discovery
    from tests.test_hubspot_dummy import _live_on_dummy, _note, _person
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "n.db"))
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)
    try:
        me = _person(hs, "david.bloch@example.com", first="David", last="Bloch", phone="+91 99000 11223")
        decoy = _person(hs, "david.bloch@elsewhere.example", first="David", last="Bloch")      # same name, someone else
        note = _note(hs, "Asked about pricing.", contact=me)
        conn = db.connect()
        rid = db.create_request(conn, "", None, "dashboard", "erasure", "t")
        db.set_seeds(conn, rid, names=["bloch david"])
        run_discovery(conn, rid, "t", [c])
        rows = {r["pointer"]: r for r in conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid,))}
        assert {f"hubspot:contact/{me}", f"hubspot:contact/{decoy}"} <= set(rows)
        assert f"hubspot:note/{note}" not in rows                               # two namesakes: contacts only, and it says so
        said = conn.execute("SELECT detail FROM audit_events WHERE request_id = ? AND action = 'jump_ran'", (rid,)).fetchone()[0]
        assert "2 HubSpot contacts match" in said
        assert weak(*rows.values())                                              # all weak, the decoy included
        assert rows[f"hubspot:contact/{me}"]["matched_on"] == "name"
        rid2 = db.create_request(conn, "", "99000-11223", "dashboard", "erasure", "t")
        run_discovery(conn, rid2, "t", [c])
        rows2 = {r["pointer"]: r for r in conn.execute("SELECT * FROM manifest_items WHERE request_id = ?", (rid2,))}
        assert f"hubspot:contact/{me}" in rows2 and f"hubspot:contact/{decoy}" not in rows2
        assert rows2[f"hubspot:contact/{me}"]["matched_on"] == "phone" and weak(rows2[f"hubspot:contact/{me}"])
    finally:
        srv.stop()


# --- any detail: company, title, city, links, IDs, "key: value" ------------------------------------------------------

def test_the_box_reads_key_value_details_links_and_bare_ids():
    got = parse("Asha Rao, company: Acme Cloud\nuser_id=u-99\nlinkedin.com/in/asha-rao; a1b2-9f3e")
    assert got["names"] == ["Asha Rao"] and not got["phones"]
    assert [(d["key"], d["shown"]) for d in got["details"]] == [
        ("company", "Acme Cloud"), ("userid", "u-99"), ("url", "linkedin.com/in/asha-rao"), ("", "a1b2-9f3e")]
    assert parse("job title: Platform Lead")["details"][0]["key"] == "title"


def test_secret_looking_values_are_never_stored_or_shown(client):
    secret = "sk-live_9f8e7d6c5b4a39281706"
    _add_contact(id="192", firstname="Kiran", lastname="Das", email="kiran.das@example.org", api_key_id=secret)
    rid, found = _search(client, f"api key: {secret}")
    assert found["hubspot:contact/192"]["include_item"] == 1                      # matched by its hash
    conn = db.connect()
    stored = json.dumps([dict(r) for r in conn.execute("SELECT * FROM requests")] +
                        [dict(r) for r in conn.execute("SELECT * FROM audit_events")] +
                        [dict(r) for r in conn.execute("SELECT * FROM manifest_items")], default=str)
    assert secret not in stored
    page = client.get(f"/requests/{rid}").text + client.get("/").text + client.get(f"/requests/{rid}/report.md").text
    assert secret not in page


def test_an_exact_id_or_link_is_ticked_and_brings_the_persons_other_records(client):
    _add_contact(id="193", firstname="Meera", lastname="Sen", email="meera.sen@example.org",
                 linkedin="https://www.linkedin.com/in/meera-sen/", app_user_id="usr-4411")
    for q in ("linkedin.com/in/meera-sen", "user_id: usr-4411", "hubspot id: 193", "usr-4411"):
        rid, found = _search(client, q)
        assert found["hubspot:contact/193"]["include_item"] == 1, q
        assert db.get_request(db.connect(), rid)["aliases"] == "meera.sen@example.org", q   # then searched by email too


def test_company_or_city_alone_is_only_weak(client):
    for q in ("company: Acme Cloud", "Acme Cloud", "title: Head of Platform"):
        _, found = _search(client, q)
        assert not found or weak(*found.values()), q
    _, found = _search(client, "company: Acme Cloud")
    assert "hubspot:contact/101" in found


def test_several_soft_details_rank_higher_but_stay_weak(client):
    _add_contact(id="194", firstname="Asha", lastname="Rao", email="asha@elsewhere.example", company="Other Co")
    _, found = _search(client, "Asha Rao, company: Acme Cloud")
    real, decoy = found["hubspot:contact/101"], found["hubspot:contact/194"]
    assert real["score"] > decoy["score"] and "matches company and name" in real["summary"]
    assert weak(real, decoy)


def test_phone_with_name_is_ticked_phone_alone_is_weak(client):
    _, alone = _search(client, "+91 98000 00101")
    assert weak(alone["hubspot:contact/101"])
    _, pair = _search(client, "Asha Rao, +91 98000 00101")
    assert pair["hubspot:contact/101"]["include_item"] == 1
    _, both = _search(client, "Asha Rao, +91 98000 00101, company: Acme Cloud")
    assert both["hubspot:contact/101"]["include_item"] == 1


def test_a_short_id_that_points_at_several_people_is_not_sure(client):
    _add_contact(id="195", firstname="Ann", lastname="One", email="ann.one@example.org", ticket_id="T-55501")
    _add_contact(id="196", firstname="Bob", lastname="Two", email="bob.two@example.org", ticket_id="T-55501")
    rid, found = _search(client, "ticket id: T-55501")
    assert {"hubspot:contact/195", "hubspot:contact/196"} <= set(found)
    assert weak(*found.values()) and not db.get_request(db.connect(), rid)["aliases"]


def test_dummy_hubspot_finds_by_company_and_by_record_id(monkeypatch, tmp_path):
    from app.discovery import run_discovery
    from app import details
    from tests.test_hubspot_dummy import _live_on_dummy, _person
    monkeypatch.setattr("app.db.DB_PATH", str(tmp_path / "d.db"))
    hs, srv, c, _ = _live_on_dummy(monkeypatch, "dummy-sandbox-full", search_per_second=1000)
    try:
        me = _person(hs, "david.bloch@example.com", first="David", last="Bloch", company="Zephyr Labs")
        conn = db.connect()
        for q, sure in (("company: Zephyr Labs", False), (f"contact id: {me}", True)):
            rid = db.create_request(conn, "", None, "dashboard", "erasure", "t")
            db.set_seeds(conn, rid, details=[details.make(*q.split(": "))])
            run_discovery(conn, rid, "t", [c])
            row = conn.execute("SELECT * FROM manifest_items WHERE request_id = ? AND pointer = ?",
                               (rid, f"hubspot:contact/{me}")).fetchone()
            assert row is not None, q
            assert row["include_item"] == 1 and (row["confidence"] == "high") is sure, q
    finally:
        srv.stop()


def test_the_button_waits_for_as_long_a_note_as_the_server_asks_for(client, monkeypatch):
    """Found in the demo: the button unlocked at 10 letters but the server wanted 15, so holding it erased nothing."""
    from app import erasure
    monkeypatch.setattr(erasure, "MIN_REASON", 15)
    rid, _ = _search(client, "Asha Rao")
    page = client.get(f"/requests/{rid}").text
    assert f"why.value.trim().length < {erasure.MIN_REASON};" in page
    assert f"At least {erasure.MIN_REASON} letters" in page


def test_by_default_weak_matches_need_no_note_but_identity_is_still_checked(client):
    rid, found = _search(client, "Asha Rao")
    base = {"approver": "priya", "confirm": "hold", "include": [str(found["hubspot:contact/101"]["id"])]}
    r = client.post(f"/requests/{rid}/approve", data=base, follow_redirects=False)
    assert "identity" in r.headers["location"]
    r = client.post(f"/requests/{rid}/approve", data={**base, "identity_method": "called back"}, follow_redirects=False)
    assert "error=" not in r.headers["location"]
    assert "(optional)" not in r.text and db.get_request(db.connect(), rid)["status"] == "approved"
