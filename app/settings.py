"""The tunable numbers, in one place, with hard limits so a typo cannot switch a safety check off.

Change a number by setting an environment variable (ERASURE_DESK_MAX_JUMPS=4) or by putting it in settings.json next to
the README ({"max_jumps": 4}) or in the file named by ERASURE_DESK_SETTINGS_FILE. Environment wins over the file.
Values outside the allowed range are refused at start-up, not silently clamped.

What each one does:
  max_jumps          identifier hops from the start of a search (more = finds more, risks more wrong people)
  max_candidates     records one search may list before it stops and says so
  max_people         a name, phone or address found on more people than this is "common" and never followed
  max_records_per_value  same idea, counted in records
  bulk_limit         ticking more records than this needs a second approver
  min_reason         characters of explanation needed when the plan rests on uncertain matches (0: the note is optional)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

# name: (default, lowest allowed, highest allowed)
DEFAULTS = {
    "max_jumps": (3, 1, 5),
    "max_candidates": (200, 10, 1000),
    "max_people": (3, 1, 10),
    "max_records_per_value": (12, 2, 50),
    "bulk_limit": (50, 1, 500),
    "min_reason": (0, 0, 200),
}


class SettingsError(ValueError):
    pass


def load() -> dict:
    values = {k: v[0] for k, v in DEFAULTS.items()}
    path = Path(os.environ.get("ERASURE_DESK_SETTINGS_FILE") or Path(__file__).resolve().parents[1] / "settings.json")
    if path.exists():
        try:
            data = json.loads(path.read_text())
        except ValueError as e:
            raise SettingsError(f"{path} is not valid JSON: {e}")
        for k, v in data.items():
            if k not in DEFAULTS:
                raise SettingsError(f"{path}: unknown setting '{k}' (known: {', '.join(DEFAULTS)})")
            values[k] = v
    for k in DEFAULTS:
        env = os.environ.get(f"ERASURE_DESK_{k.upper()}")
        if env not in (None, ""):
            values[k] = env
    for k, (default, lo, hi) in DEFAULTS.items():
        try:
            n = int(values[k])
        except (TypeError, ValueError):
            raise SettingsError(f"setting {k} must be a whole number, got {values[k]!r}")
        if not lo <= n <= hi:
            raise SettingsError(f"setting {k}={n} is outside the allowed range {lo} to {hi}")
        values[k] = n
    return values


VALUES = load()


def get(name: str) -> int:
    return VALUES[name]
