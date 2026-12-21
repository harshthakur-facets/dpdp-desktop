"""The desk only READS the DPO mailbox. This fails if anything in the app can send, compose or reply to email."""

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
SEND_MODULES = {"smtplib", "smtpd", "aiosmtplib", "yagmail", "sendgrid", "mailgun", "postmarker", "smtp", "boto3", "botocore",
                "email.mime", "email.message", "mailchimp_transactional", "resend"}
SEND_CALLS = {"sendmail", "send_message", "send_mail", "sendmail_async", "starttls", "SendEmail", "send_raw_email", "send_email",
              "sendRawEmail", "append"}   # IMAP append would write a message into the mailbox
SEND_WORDS = ("send", "compose", "reply", "forward", "draft")


def _modules():
    return [p for p in APP.rglob("*.py") if "vendored" not in p.parts]


def test_no_app_module_imports_a_mail_sending_library():
    bad = []
    for p in _modules():
        for n in ast.walk(ast.parse(p.read_text())):
            names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
            bad += [f"{p.name}: {x}" for x in names if x.split(".")[0] in SEND_MODULES or x in SEND_MODULES]
    assert not bad, bad


def test_no_app_module_calls_a_send_function_or_writes_to_the_mailbox():
    bad = []
    for p in _modules():
        for n in ast.walk(ast.parse(p.read_text())):
            if isinstance(n, ast.Call):
                f = n.func
                name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
                if name in SEND_CALLS and not (name == "append" and not _imap_like(f)):
                    bad.append(f"{p.name}:{n.lineno} {name}")
    assert not bad, bad


def _imap_like(f) -> bool:
    """list.append is everywhere; only flag .append on something named like a mailbox connection."""
    base = f.value
    return isinstance(base, ast.Name) and base.id in {"m", "imap", "mail", "mailbox", "conn_imap"}


def test_no_route_can_send_compose_or_reply():
    from app.main import app
    paths = [getattr(r, "path", "") for r in app.routes]
    bad = [p for p in paths if any(w in p.lower() for w in SEND_WORDS)]
    assert not bad, bad
    assert "/intake/email" not in paths


def test_mailbox_is_opened_read_only():
    src = (APP / "mailbox.py").read_text()
    assert "readonly=True" in src and "BODY.PEEK" in src
    for forbidden in (".store(", ".copy(", ".expunge(", ".append(", ".delete("):
        assert forbidden not in src, forbidden
