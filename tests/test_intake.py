from app.intake import parse_dpo_email


def test_erasure_email():
    raw = "From: Asha Rao <Asha.Rao@example.com>\nTo: dpo@facets.cloud\nSubject: Delete my data\n\nPlease remove everything. My number is +91 98000 00101."
    p = parse_dpo_email(raw)
    assert {k: p[k] for k in ("email", "subject", "request_type", "phone")} == {
        "email": "asha.rao@example.com", "subject": "Delete my data", "request_type": "erasure", "phone": "+91 98000 00101"}
    assert p["display_name"] == "Asha Rao" and p["names"] == [] and p["addresses"] == []


def test_access_email_without_headers():
    p = parse_dpo_email("Hi, I'm ben.cole@example.org. What data do you have about me?")
    assert p["email"] == "ben.cole@example.org" and p["request_type"] == "access"


def test_unclear_email_becomes_request(client):
    r = client.post("/intake/email", data={"raw": "From: x@example.com\nSubject: Hello\n\nQuestion about you."},
                    follow_redirects=False)
    rid = r.headers["location"].rsplit("/", 1)[1]
    page = client.get(f"/requests/{rid}").text
    assert "dpo_email" in page and "unclear" in page
