"""The jumping search on tiny hand-made stores: what it follows, what it refuses to follow, and its limits."""

from app import jump
from app.connectors.base import Connector, Rec


class Fake(Connector):
    name = "fake"

    def __init__(self, recs):
        self.recs = recs

    def iter_records(self):
        return self.recs


def person(i, email, name="", address="", phone="", own=True, **kw):
    return Rec("fake", f"fake:rec/{i}", "contact", "personal_data", "rec", "2026-01-01", "delete",
               own_id=f"fake:{i}" if own else None, emails=[email] if isinstance(email, str) else list(email),
               names=[name] if name else [], addresses=[address] if address else [], phones=[phone] if phone else [], **kw)


def run(recs, **kw):
    return jump.run([Fake(recs)], kw.pop("emails", []), kw.pop("phone", ""), kw.pop("names", ()), kw.pop("addresses", ()))


def test_exact_email_is_high_and_children_follow():
    parent = person(1, "a@x.example")
    child = Rec("fake", "fake:call/2", "call", "personal_data", "call", None, "delete", links=["fake:1"])
    r = run([parent, child], emails=["A@x.example"])
    assert r.cands["fake:rec/1"].score == 1.0 and r.cands["fake:call/2"].score >= jump.HIGH
    assert [h["via"] for h in r.cands["fake:call/2"].hops] == ["email", "association"]


def test_name_only_is_never_high():
    r = run([person(1, "a@x.example", "Anita Rao"), person(2, "b@y.example", "Anita Rao")], names=["Anita Rao"])
    assert set(r.cands) == {"fake:rec/1", "fake:rec/2"}
    assert all(c.score < jump.HIGH for c in r.cands.values())


def test_very_common_name_is_not_followed():
    recs = [person(i, f"r{i}@x.example", "Ravi Kumar") for i in range(jump.MAX_PEOPLE + 1)]
    r = run(recs, names=["Ravi Kumar"])
    assert r.cands == {} and r.stats["too_common"]


def test_short_name_and_short_address_refused():
    r = run([person(1, "a@x.example", "Anita")], names=["Anita"], addresses=["Pune"])
    assert r.cands == {} and len(r.stats["too_short"]) == 2


def test_shared_address_from_a_trusted_record_does_not_reach_the_other_person():
    me = person(1, "me@x.example", address="7 Park Street Kolkata")
    spouse = person(2, "spouse@x.example", address="7 Park Street Kolkata")
    r = run([me, spouse], emails=["me@x.example"])
    assert "fake:rec/2" not in r.cands


def test_shared_address_as_the_only_clue_tags_both_unticked():
    me = person(1, "me@x.example", address="7 Park Street Kolkata")
    spouse = person(2, "spouse@x.example", address="7 Park Street, Kolkata 700016")
    r = run([me, spouse], addresses=["7 Park Street Kolkata"])
    assert set(r.cands) == {"fake:rec/1", "fake:rec/2"} and all(c.score < jump.HIGH for c in r.cands.values())


def test_phone_on_many_people_is_not_followed_and_is_reported():
    recs = [person(i, f"p{i}@x.example", phone="+91 98000 12003") for i in range(5)]
    r = run(recs, phone="+91 98000 12003")
    assert r.cands == {} and r.common_phones == {"9800012003"}


def test_secondary_email_is_possible_not_high():
    a = person(1, ["me@x.example", "old@y.example"])
    b = person(2, "old@y.example")
    r = run([a, b], emails=["me@x.example"])
    assert r.cands["fake:rec/1"].score == 1.0 and r.cands["fake:rec/2"].score == jump.EDGE["alias"] < jump.HIGH


def test_account_id_is_a_strong_hop():
    a = person(1, "me@x.example", ids=["acct:u1"])
    b = person(2, "work@z.example", ids=["acct:u1"])
    r = run([a, b], emails=["me@x.example"])
    assert r.cands["fake:rec/2"].score >= jump.HIGH and r.cands["fake:rec/2"].hops[-1]["via"] == "account"


def test_hop_limit():
    recs = [person(i, [f"e{i}@x.example", f"e{i + 1}@x.example"]) for i in range(8)]
    r = run(recs, emails=["e0@x.example"])
    assert set(r.cands) == {f"fake:rec/{i}" for i in range(jump.MAX_JUMPS + 1)}      # start + 3 hops, then it stops
    assert r.stats["max_jumps_used"] == jump.MAX_JUMPS


def test_candidate_cap(monkeypatch):
    monkeypatch.setattr(jump, "MAX_CANDIDATES", 5)
    parent = person(0, "me@x.example")
    kids = [Rec("fake", f"fake:k/{i}", "call", "personal_data", "k", None, "delete", links=["fake:0"]) for i in range(30)]
    r = run([parent] + kids, emails=["me@x.example"])
    assert len(r.cands) == 5 and r.stats["capped"]


def test_mention_in_someone_elses_text_is_redact_and_not_a_springboard():
    note = Rec("fake", "fake:note/1", "note", "personal_data", "note", None, "redact", text_emails=["me@x.example", "other@y.example"])
    other = person(2, "other@y.example")
    r = run([note, other], emails=["me@x.example"])
    assert r.cands["fake:note/1"].action == "redact"
    assert "fake:rec/2" not in r.cands      # the other person named in the note is not pulled in


def test_held_record_is_never_a_candidate_but_its_children_are_found():
    parent = person(1, "me@x.example", held=True)
    child = Rec("fake", "fake:call/2", "call", "personal_data", "call", None, "delete", links=["fake:1"])
    r = run([parent, child], emails=["me@x.example"])
    assert set(r.cands) == {"fake:call/2"}


def test_review_page_shows_why_each_record_is_there(client):
    from tests.conftest import discovered
    rid = discovered(client)
    page = client.get(f"/requests/{rid}").text
    assert "why is this here?" in page and "matched hubspot:contact/101" in page
