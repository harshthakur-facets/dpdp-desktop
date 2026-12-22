"""THE test desk: one web page that searches every store together, with fake people only.

    python -m testbed.serve_test        then open http://127.0.0.1:8766

  * HubSpot: the developer TEST account, live. Reads HUBSPOT_ACCESS_TOKEN (or HUBSPOT_TOKEN) from your terminal; it is
    never printed or saved. Refuses to start unless the token is for account 248463046 (or
    ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID) and HubSpot reports it as a developer test account or sandbox.
  * Praxis: the local test database (testbed/praxis_local.py), started here if it is not running (that puts the fake
    people back).
  * The other stores are the usual mocks.

Erase really erases the fake data. Add --read-only to search without changing anything. One database for all requests:
testbed/work/test_desk.db. Put the fake data back with `python -m testbed.praxis_local reset` and
`python -m testbed.hubspot_live_seed --refresh`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PORT = 8766
TEST_PORTAL = "248463046"
ROOT = Path(__file__).resolve().parent


def configure(read_only: bool) -> None:
    """Sets the environment the app reads. Set here, not taken from the terminal, so it can only point at test data."""
    from testbed import praxis_local as pl
    os.environ.setdefault("HUBSPOT_ACCESS_TOKEN", os.environ.get("HUBSPOT_TOKEN", ""))
    os.environ.setdefault("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", TEST_PORTAL)
    os.environ.pop("HUBSPOT_BASE_URL", None)
    from testbed.hubspot_live_seed import HS
    HS()   # exits unless the token is for the named developer test account / sandbox
    os.environ["ERASURE_DESK_HUBSPOT"] = "live"
    if pl._pid() is None:
        pl.up()
    os.environ["PRAXIS_MONGO_URI"] = pl.uri("reader" if read_only else "eraser")
    os.environ["PRAXIS_MONGO_DB"] = pl.DB_NAME
    for var in ("ERASURE_DESK_HUBSPOT_SANDBOX_WRITES", "ERASURE_DESK_ALLOW_REAL_ERASE"):
        os.environ.pop(var, None)
        if not read_only:
            os.environ[var] = "1"
    os.environ.setdefault("ERASURE_DESK_PSEUDO_KEY", "local-test-key")
    (ROOT / "work").mkdir(exist_ok=True)
    os.environ["ERASURE_DESK_DB"] = str(ROOT / "work" / "test_desk.db")


def main():
    read_only = "--read-only" in sys.argv[1:]
    configure(read_only)
    import uvicorn
    from app.main import app
    print(f"Test desk (HubSpot test account and local Praxis, {'search only' if read_only else 'can erase'}): "
          f"open http://127.0.0.1:{PORT}", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
