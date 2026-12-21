"""A dummy HubSpot: a local web server that answers like HubSpot's CRM API, seeded with invented people.

    python -m testbed.hubspot_dummy              # listens on http://127.0.0.1:8899

Built so the real connector (app/connectors/hubspot_live.py) can be run end to end without a HubSpot account.
The request and response shapes follow HubSpot's public API reference (developers.hubspot.com) and its OpenAPI specs
(github.com/HubSpot/HubSpot-public-api-spec-collection, read on 21 Dec 2026). Nothing from those specs is copied here.
It is a model of HubSpot, not HubSpot: see README "Dummy HubSpot" for what it cannot prove.
"""

from testbed.hubspot_dummy.server import DummyHubSpot, TOKENS, make_app  # noqa: F401
