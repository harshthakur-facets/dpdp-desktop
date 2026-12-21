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


def test_the_dpo_email_page_is_gone_and_the_mailbox_is_still_read(client):
    """The desk only READS the DPO mailbox. The paste-an-email page was removed; reading goes through the mailbox poll."""
    assert client.get("/intake/email").status_code == 404
    assert client.post("/intake/email", data={"raw": "From: x@example.com\n\nhi"}).status_code in (404, 405)
    assert "DPO email" not in client.get("/").text and "/intake/email" not in client.get("/").text
    assert client.post("/mailbox/poll", follow_redirects=False).status_code in (200, 303)   # reading still works
