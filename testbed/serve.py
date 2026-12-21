"""Opens the Erasure Desk web page on the fake test bed, so you can click through it yourself.

    python -m testbed.serve        then open http://127.0.0.1:8765

The inbox is the 22 fake DPO emails. Press "Check mailbox now" (or wait for the poller) and the requests appear.
All data is invented and local. It will not start if a real token or database address is set.
"""

from __future__ import annotations

import os
from pathlib import Path

from testbed.run import ROOT, prepare


def main():
    cases, connectors, inbox = prepare(ROOT / "data", ROOT / "work")
    os.environ["ERASURE_DESK_INBOX_DIR"] = str(inbox)
    from app import connectors as pkg
    pkg.ALL_CONNECTORS[:] = connectors          # the app now searches the fake stores
    import uvicorn
    from app.main import app
    print("Test bed ready: 5 fake stores, 22 fake emails. Open http://127.0.0.1:8765")
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")


if __name__ == "__main__":
    main()
