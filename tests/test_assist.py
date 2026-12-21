from types import SimpleNamespace

from app import assist
from app.pii import find_pii, mask_pii


class FakeClient:
    def __init__(self, reply):
        self.reply, self.seen = reply, None
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.seen = kw["messages"][0]["content"]
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=self.reply)])


def test_claude_sees_masked_email_only():
    fake = FakeClient('Sure: {"request_type": "erasure", "confidence": 0.9, "reason": "asks to delete", "scope": "all"}')
    raw = "From: asha.rao@example.com\n\nDelete me. Call +91 98000 00101. key AKIAABCDEFGHIJKLMNOP"
    out = assist.classify_email(raw, client=fake)
    assert out["request_type"] == "erasure"
    assert "asha.rao@example.com" not in fake.seen and "98000" not in fake.seen and "AKIA" not in fake.seen


def test_bad_reply_is_ignored():
    assert assist.classify_email("hi", client=FakeClient("not json")) is None
    assert assist.classify_email("hi", client=FakeClient('{"request_type": "launch rockets"}')) is None


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("ERASURE_DESK_USE_CLAUDE", raising=False)
    assert assist.classify_email("delete me") is None


def test_pii_finder_basic():
    types = {h["type"] for h in find_pii("Mail asha.rao@example.com or call +91 98000 00101")}
    assert {"EMAIL_ADDRESS", "PHONE_NUMBER"} <= types
    assert "asha" not in mask_pii("Mail asha.rao@example.com").lower()


def test_free_text_scan_flags_unlinked_note():
    from app.scanners import free_text
    res = free_text.scan()
    n2 = next(r for r in res["rows"] if r["where"] == "hubspot:note/n2")
    assert not n2["linked_to_contact"] and n2["entities"].get("EMAIL_ADDRESS") == 2
