from app.scanners import personal_data, retention, vendors


def make_repo(tmp_path):
    repo = tmp_path / "demo-repo"
    (repo / "stores").mkdir(parents=True)
    (repo / "stores" / "users.py").write_text(
        'COLLECTION_NAME = "users"\n'
        'class User:\n    email: str\n    first_name: str\n    phone_number: str\n'
        'ADMIN = "boss@facets.cloud"\n'
        'import hubspot\nHUBSPOT_API_KEY = os.environ["HUBSPOT_API_KEY"]\n'
        'SECRET = "sk-abcdefghijklmnopqrstuvwxyz123456"\n'
    )
    (repo / "logs.json").write_text('{"loki": {"retention": "30d"}}\n')
    (repo / "bucket.json").write_text('{"versioning": true}\n')
    (repo / ".git").mkdir()
    (repo / ".git" / "config").write_text("email = hidden@example.com")
    return str(repo)


def test_personal_data_scan(tmp_path):
    res = personal_data.scan([make_repo(tmp_path)])
    kinds = {f["kind"] for f in res["fields"]}
    assert {"email", "name", "phone"} <= kinds
    assert {"kind": "mongo_collection", "name": "users"} .items() <= res["stores"][0].items()
    text = str(res)
    assert "boss@facets.cloud" not in text and "abcdefghijklmnop" not in text  # masked
    assert ".git" not in text


def test_vendor_finder(tmp_path):
    res = vendors.scan([make_repo(tmp_path)])
    hub = next(v for v in res["vendors"] if v["vendor"] == "HubSpot")
    assert hub["key_vars"] == ["HUBSPOT_API_KEY"]


def test_retention_check(tmp_path):
    res = retention.scan([make_repo(tmp_path)])
    verdicts = {f["where"].split("/")[-1].split(":")[0]: f["verdict"] for f in res["findings"]}
    assert verdicts["logs.json"] == "below 1-year log minimum"
    assert verdicts["bucket.json"].startswith("versioned")
