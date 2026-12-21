"""Connectors: one file per data store.

Every connector answers the same question: "what do you hold about this
person?" and returns a list of Finding objects. Findings carry a pointer
(where the record is) and a hash of the matched value, never the value itself.
"""

from __future__ import annotations

from app.connectors.base import Connector, Finding
from app.connectors.hubspot_mock import HubSpotMockConnector
from app.connectors.praxis_mongo import PraxisMongoConnector
from app.connectors.smartlead_mock import SmartleadMockConnector
from app.connectors.clickup_mock import ClickUpMockConnector
from app.connectors.billing_mock import BillingMockConnector

import os


def _hubspot() -> Connector:
    """Mock by default. ERASURE_DESK_HUBSPOT=live switches to a real account (point it at a sandbox first)."""
    if os.environ.get("ERASURE_DESK_HUBSPOT", "mock").lower() == "live":
        from app.connectors.hubspot_live import HubSpotLiveConnector
        return HubSpotLiveConnector()
    return HubSpotMockConnector()


# The list of connectors discovery will run. Add new stores here.
ALL_CONNECTORS: list[Connector] = [
    _hubspot(), PraxisMongoConnector(), SmartleadMockConnector(), ClickUpMockConnector(),
]

def mode_label(c: Connector) -> dict:
    """What a connector really is, for the pages: {'live': bool, 'label': text, 'erase': text}. HubSpot live is the real
    API (a developer test account while writes are limited to one), never 'mock'."""
    if hasattr(c, "mode_label"):
        return c.mode_label()
    live = getattr(c, "mock", True) is False
    return {"live": live, "label": "live" if live else "mock",
            "erase": ("can erase" if c.can_erase else "read-only") + ("" if live else " (mock data only)")}


__all__ = ["mode_label", "Connector", "Finding", "ALL_CONNECTORS", "BillingMockConnector"]
