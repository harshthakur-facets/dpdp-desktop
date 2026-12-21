"""python -m testbed.hubspot_dummy [--port 8899] [--chaos 0.1] [--strict-tokens] [--retry-after]

Starts the dummy HubSpot on http://127.0.0.1:8899 so you can point the Erasure Desk at it and click through:

    export ERASURE_DESK_HUBSPOT=live HUBSPOT_BASE_URL=http://127.0.0.1:8899 HUBSPOT_ACCESS_TOKEN=dummy-sandbox-full
    export ERASURE_DESK_HUBSPOT_SANDBOX_WRITES=1 ERASURE_DESK_HUBSPOT_SANDBOX_PORTAL_ID=90000001
    uvicorn app.main:app --port 8000

Tokens it accepts (all invented): dummy-sandbox-full, dummy-sandbox-readonly, dummy-production (a different account id).
"""

import argparse

import uvicorn

from testbed.hubspot_dummy.seed import CASES
from testbed.hubspot_dummy.server import TOKENS, DummyHubSpot, make_app


def main():
    ap = argparse.ArgumentParser(description="Dummy HubSpot CRM API with invented people (local only)")
    ap.add_argument("--port", type=int, default=8899)
    ap.add_argument("--chaos", type=float, default=0.0, help="share of answers turned into 429 or 502 on purpose, 0 to 0.5")
    ap.add_argument("--strict-tokens", action="store_true", help="text search splits addresses at @ and . (pessimistic)")
    ap.add_argument("--retry-after", action="store_true", help="send Retry-After on 429 (HubSpot usually does not)")
    ap.add_argument("--burst", type=int, default=100, help="requests per 10 seconds per token (100 Free/Starter, 190 Pro/Ent)")
    a = ap.parse_args()
    if not 0 <= a.chaos <= 0.5:
        ap.error("--chaos must be between 0 and 0.5")
    hs = DummyHubSpot(burst_limit=a.burst, chaos=a.chaos, send_retry_after=a.retry_after,
                      tokeniser="strict" if a.strict_tokens else "words")
    print(f"Dummy HubSpot on http://127.0.0.1:{a.port}  (invented data, nothing leaves this computer)")
    for t, (portal, scopes) in TOKENS.items():
        print(f"  token {t:24} portal {portal}  {len(scopes)} scopes")
    print("  people:", ", ".join(c["email"] for c in CASES.values()))
    print("  control: GET /__dummy/log, GET /__dummy/state, POST /__dummy/reset")
    uvicorn.run(make_app(hs), host="127.0.0.1", port=a.port, log_level="warning")


if __name__ == "__main__":
    main()
