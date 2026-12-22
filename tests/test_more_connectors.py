from app.connectors.clickup_mock import ClickUpMockConnector
from app.connectors.smartlead_mock import SmartleadMockConnector


def make(cls, tmp_path):
    c = cls(state=tmp_path / f"{cls.name}.json")
    return c


def test_smartlead_discover_and_erase(tmp_path):
    c = make(SmartleadMockConnector, tmp_path)
    found = {f.pointer: f for f in c.discover("Asha.Rao@example.com")}
    assert set(found) == {"smartlead:leads/l1", "smartlead:messages/m1", "smartlead:messages/m2", "smartlead:messages/m4"}
    assert found["smartlead:messages/m4"].action == "redact"  # Ben's reply quotes Asha: redact, don't delete Ben's mail
    for f in found.values():
        c.erase(f.pointer, f.action, "asha.rao@example.com", None)
    assert c.discover("asha.rao@example.com") == []
    data = c._load()
    assert len(data["leads"]) == 2 and any(m["id"] == "m4" for m in data["messages"])


def test_clickup_discover_and_erase(tmp_path):
    c = make(ClickUpMockConnector, tmp_path)
    found = {f.pointer: f for f in c.discover("asha.rao@example.com")}
    assert set(found) == {"clickup:tasks/t1#description", "clickup:tasks/t2#assignee",
                          "clickup:comments/c1", "clickup:comments/c2"}
    for f in found.values():
        c.erase(f.pointer, f.action, "asha.rao@example.com", None)
    assert c.discover("asha.rao@example.com") == []
    data = c._load()
    assert [t["id"] for t in data["tasks"]] == ["t1", "t2", "t3"]          # tasks stay: company work
    assert next(t for t in data["tasks"] if t["id"] == "t2")["assignees"] == ["priya@facets.example"]
    assert [c_["id"] for c_ in data["comments"]] == ["c2", "c3"]            # her own comment is gone


def test_data_map_page(client):
    page = client.get("/data-map").text
    assert "Smartlead" in page and "Open decisions" in page
    from app.data_map import STORES
    from app.connectors import ALL_CONNECTORS
    names = {c.name for c in ALL_CONNECTORS}
    assert {s["connector"] for s in STORES if s["connector"]} <= names  # every named connector really exists


def test_data_map_is_complete_and_marked():
    from app import data_map as dm
    assert len(dm.STORES) >= 30
    names = [s["name"] for s in dm.STORES]
    assert len(names) == len(set(names))
    for needle in ("HubSpot", "Smartlead", "Apollo", "Exa", "RB2B", "Mailboxes", "Ad platforms", "Mongo daily snapshots", "Praxis"):
        assert any(needle in n for n in names), needle
    keys = [k for k, _ in dm.FIELDS]
    for s in dm.STORES:
        assert s["group"] in dm.GROUPS and s["auto"] in ("yes", "partial", "no")
        assert set(s["cells"]) == set(keys)                            # every store answers every question
        for c in s["cells"].values():
            assert c["level"] in "viun" and c["segs"] and all(lv in "viun" for lv, _ in c["segs"])
        assert sum(s["counts"].values()) == len(keys) - 1              # the "still to find out" cell is a note, not counted


def test_every_store_on_the_map_has_something_verified():
    from app import data_map as dm
    # Pure guesses were taken off the map (2026-12-22). Control-plane and saas-cp-go is kept on request: not audited yet.
    assert [st["name"] for st in dm.STORES if not st["counts"]["v"]] == ["Control-plane and saas-cp-go (product backend)"]


def test_data_map_never_holds_secrets_or_personal_values():
    from app import data_map as dm
    blob = " ".join(c["text"] for s in dm.STORES for c in s["cells"].values()).lower()
    for bad in ("password=", "secret=", "token=", "@example.com"):
        assert bad not in blob
    assert "root" in blob and "2026-12-21" in blob                    # the Mongo auth change is recorded


def test_data_map_page_shows_marks_and_filters(client):
    page = client.get("/data-map").text
    assert "dm-q" in page and "seg-u" in page and "seg-v" in page
    assert page.count('<details class="store"') >= 30


def test_parked_stores_are_collapsed_not_deleted(client):
    from app.data_map import STORES
    assert any(s["parked"] and s["name"] == "Smartlead" for s in STORES)
    page = client.get("/data-map").text
    assert "Parked for now (2)" in page and "Closed for now" in page and page.count('<details class="store"') == len(STORES)
    main, parked = page.split("Parked for now")
    assert "<b>Smartlead</b>" not in main and "<b>Smartlead</b>" in parked   # it sits inside the collapsed block
