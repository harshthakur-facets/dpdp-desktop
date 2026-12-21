"""Reads the DPO mailbox. Read-only: it never marks, moves, deletes or sends mail.

Source, in order:
  1. IMAP, when ERASURE_DESK_IMAP_HOST, _USER and _PASSWORD are set (Gmail / Google Workspace:
     imap.gmail.com with an app password, or a mailbox you forward dpo@facets.cloud into).
  2. Otherwise a folder of sample .eml files (mock_data/inbox), so the whole flow can be demoed.
"""

from __future__ import annotations

import imaplib
import os
from pathlib import Path

from app import automation, db

MOCK_INBOX = Path(__file__).resolve().parents[1] / "mock_data" / "inbox"


class FolderInbox:
    label = "sample emails in mock_data/inbox"

    def __init__(self, folder: Path = MOCK_INBOX):
        self.folder = folder

    def fetch(self):
        for p in sorted(self.folder.glob("*.eml")):
            yield p.read_text(errors="replace")


class ImapInbox:
    def __init__(self, host, user, password, folder="INBOX", days=14, imap_cls=imaplib.IMAP4_SSL):
        self.host, self.user, self.password, self.folder, self.days, self.imap_cls = host, user, password, folder, days, imap_cls
        self.label = f"IMAP {user}@{host}/{folder} (read-only)"

    def fetch(self):
        from datetime import datetime, timedelta
        since = (datetime.now() - timedelta(days=self.days)).strftime("%d-%b-%Y")
        m = self.imap_cls(self.host)
        try:
            m.login(self.user, self.password)
            m.select(self.folder, readonly=True)  # read-only: nothing gets marked as read
            _, data = m.search(None, "SINCE", since)
            for num in data[0].split():
                _, parts = m.fetch(num, "(BODY.PEEK[])")
                yield parts[0][1].decode(errors="replace")
        finally:
            try:
                m.logout()
            except Exception:
                pass


def get_source():
    host, user, pw = (os.environ.get(f"ERASURE_DESK_IMAP_{k}") for k in ("HOST", "USER", "PASSWORD"))
    if host and user and pw:
        return ImapInbox(host, user, pw, os.environ.get("ERASURE_DESK_IMAP_FOLDER", "INBOX"))
    folder = os.environ.get("ERASURE_DESK_INBOX_DIR")  # e.g. the local test bed's fake mailbox
    return FolderInbox(Path(folder)) if folder else FolderInbox()


def poll_once(source=None, connectors=None) -> dict:
    """Reads the mailbox and runs the automatic path on every email not seen before."""
    source = source or get_source()
    counts: dict[str, int] = {}
    with db.connect() as conn:
        for raw in source.fetch():
            try:
                res = automation.process_email(conn, raw, connectors)
            except Exception as e:  # one bad email must not stop the rest
                res = {"outcome": f"error:{type(e).__name__}"}
            counts[res["outcome"]] = counts.get(res["outcome"], 0) + 1
        db.audit(conn, None, automation.BOT, "mailbox_polled", {"source": source.label, **counts})
        conn.commit()
    return counts
