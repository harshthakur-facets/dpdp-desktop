"""Shared plumbing for mock connectors that keep their fake data in a JSON file.

mock_data/<name>.json is the clean seed and is never changed. Erasing works on a copy,
mock_data/<name>_state.json, so the demo can be reset.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from app.connectors.base import Connector
from app import minimise
from app.matching import record_mentions

MOCK_DIR = Path(__file__).resolve().parents[2] / "mock_data"


INTERNAL_FIELDS = {"restricted", "active", "keep_until"}


class JsonMockConnector(Connector):
    read_only = True
    can_erase = True  # mock only: edits the local state file, never a real system

    def __init__(self, seed: Path | None = None, state: Path | None = None):
        self.seed = seed or MOCK_DIR / f"{self.name}.json"
        self.state = state or MOCK_DIR / f"{self.name}_state.json"

    def reset(self) -> None:
        shutil.copyfile(self.seed, self.state)

    def _load(self) -> dict:
        if not self.state.exists():
            self.reset()
        return json.loads(self.state.read_text())

    def _save(self, data: dict) -> None:
        self.state.write_text(json.dumps(data, indent=2))

    def leftover_scan(self, email: str, phone: str | None = None) -> list[str]:
        """Searches every field of every record for the email or phone."""
        hits = []
        for coll, recs in self._load().items():
            if coll.startswith("_"):
                continue
            for rec in recs:
                if record_mentions(rec, email, phone):
                    hits.append(f"{self.name}:{coll}/{rec.get('id')}")
        return hits

    def _split(self, pointer: str) -> tuple[str, str]:
        """'smartlead:leads/7' -> ('leads', '7')"""
        _, rest = pointer.split(":", 1)
        coll, rid = rest.split("/", 1)
        return coll, rid

    def _locate(self, data: dict, pointer: str):
        """Finds the record a pointer names (ignoring any '#part'). Returns None when it is gone."""
        coll, rid_part = self._split(pointer)
        rid = rid_part.partition("#")[0]
        return next((r for r in data.get(coll, []) if r.get("id") == rid), None)

    def peek(self, pointer: str, fields: list[str]) -> dict:
        rec = self._locate(self._load(), pointer)
        if rec is None:
            return {}
        return {k: rec[k] for k in fields if k in rec and k not in INTERNAL_FIELDS}

    def raw_records(self) -> dict:
        return {f"{self.name}:{coll}/{r.get('id')}": r for coll, recs in self._load().items()
                if not coll.startswith("_") and isinstance(recs, list) for r in recs if isinstance(r, dict)}

    def versions(self, pointers: list[str]) -> dict:
        data = self._load()
        out = {}
        for p in pointers:
            rec = self._locate(data, p)
            if rec is not None:
                out[p] = self.content_stamp(rec)
        return out

    def can_vault(self, pointer: str) -> bool:
        return "#" not in pointer

    def snapshot(self, pointer: str):
        """The record and every record in the store that points at it (an id field holding its id)."""
        import copy
        data = self._load()
        rec = self._locate(data, pointer)
        if rec is None:
            return None
        coll, rid = self._split(pointer)
        linked = [{"collection": c2, "id": r.get("id"), "record": copy.deepcopy(r)}
                  for c2, recs in data.items() if not c2.startswith("_") and isinstance(recs, list)
                  for r in recs if isinstance(r, dict) and r is not rec
                  and any(k.endswith("_id") and str(v) == str(rid) for k, v in r.items())]
        return {"store": self.name, "pointer": pointer, "collection": coll, "record": copy.deepcopy(rec), "linked": linked}

    def lock(self, pointer: str, email: str, until: str) -> str:
        """Takes the record out of active use and keeps a restricted copy until `until` (DPDP Rule 8(3)).
        The data itself is kept as it is: it is exactly what the law makes us retain."""
        data = self._load()
        rec = self._locate(data, pointer)
        if rec is None:
            return "not_found"
        rec["restricted"], rec["active"], rec["keep_until"] = True, False, until
        coll = self._split(pointer)[0]
        rec2 = minimise.reduce(self.name, coll, rec)
        if rec2 is not rec:
            rec.clear()
            rec.update(rec2)
        self._save(data)
        return "held"
