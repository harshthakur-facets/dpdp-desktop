"""Opens the Erasure Desk web page wired to the REAL HubSpot developer TEST account, so you can search it yourself.

    python -m testbed.serve_hubspot_test        then open http://127.0.0.1:8766

Reads the token from HUBSPOT_ACCESS_TOKEN (or HUBSPOT_TOKEN) in your terminal; it is never printed or saved.
Refuses to start unless the token belongs to account 248463046 (or ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID) and HubSpot
reports it as a developer test account or sandbox. HubSpot is live; the other stores are the usual mocks. Requests are
kept in their own database (testbed/work/hubspot_test.db), apart from the normal one.
Reset the account to the seeded state with: python -m testbed.hubspot_live_seed --refresh
"""

from __future__ import annotations

import os
from pathlib import Path

TEST_PORTAL = "248463046"
ROOT = Path(__file__).resolve().parent


def main():
    os.environ.setdefault("HUBSPOT_ACCESS_TOKEN", os.environ.get("HUBSPOT_TOKEN", ""))
    os.environ.setdefault("ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID", TEST_PORTAL)
    os.environ.pop("HUBSPOT_BASE_URL", None)
    from testbed.hubspot_live_seed import HS
    HS()  # exits unless the token is for the named developer test account / sandbox
    os.environ["ERASURE_DESK_HUBSPOT"] = "live"
    os.environ["ERASURE_DESK_HUBSPOT_SANDBOX_WRITES"] = "1"
    (ROOT / "work").mkdir(exist_ok=True)
    os.environ.setdefault("ERASURE_DESK_DB", str(ROOT / "work" / "hubspot_test.db"))
    import uvicorn
    from app.main import app
    print(f"Erasure Desk on the HubSpot TEST account {os.environ['ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID']}: "
          "open http://127.0.0.1:8766")
    uvicorn.run(app, host="127.0.0.1", port=8766, log_level="warning")


if __name__ == "__main__":
    main()
