"""Writes docs/data-map.md from app/data_map.py, so the document and the Data map page cannot drift apart.

    python -m app.export_data_map
"""

from __future__ import annotations

import re
from pathlib import Path

from app import data_map

OUT = Path(__file__).resolve().parents[1] / "docs" / "data-map.md"
MARK = {"v": "✔", "i": "~", "u": "?", "n": ""}
AUTO = {"yes": "automatable", "partial": "partly automatable", "no": "manual for now"}


def _anchor(title: str) -> str:
    """The id GitHub gives a heading, so the summary tables can link to it."""
    return re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")


def _title(store) -> str:
    return store["name"] + (" (parked)" if store["parked"] else "")


def render() -> str:
    stores = data_map.STORES
    total = {k: sum(s["counts"][k] for s in stores) for k in "viu"}
    grouped = [(g, [s for s in stores if s["group"] == g]) for g in data_map.GROUPS]
    grouped = [(g, rows) for g, rows in grouped if rows]
    out = ["# Data map", "",
           "Every place Facets may hold a person's data, and what is known about it. Technical summary, not legal advice.", "",
           f"**{len(stores)}** data stores · **{total['v']}** facts verified · **{total['i']}** inferred · "
           f"**{total['u']}** unknown", "",
           "Marks: ✔ verified from code, config or stated by the author · ~ inferred · ? unknown", "",
           "Generated from `app/data_map.py` (`python -m app.export_data_map`): edit that file, not this one. The website, "
           "forms and tag findings are in [data-map-detail.md](data-map-detail.md).", "",
           "**Contents:** [Overview](#overview) · [Open decisions](#open-decisions) · [Store by store](#store-by-store)", "",
           "## Overview"]
    for group, rows in grouped:
        out += ["", f"### {group}", "", "| Store | Deletion | Connector | ✔ | ~ | ? |", "| --- | --- | --- | --: | --: | --: |"]
        for s in rows:
            c = s["counts"]
            out.append(f"| [{_title(s)}](#{_anchor(_title(s))}) | {AUTO.get(s['auto'], s['auto'])} | "
                       f"{s['connector'] or '-'} | {c['v']} | {c['i']} | {c['u']} |")
    out += ["", "## Open decisions", ""]
    out += [f"{i}. {d}" for i, d in enumerate(data_map.DECISIONS, 1)]
    out += ["", "## Store by store"]
    for _group, rows in grouped:
        for s in rows:
            out += ["", f"### {_title(s)}", ""]
            if s["closed_note"]:
                out += [s["closed_note"], ""]
            out += ["| | |", "| --- | --- |"]
            for cell in s["cells"].values():
                text = "<br>".join(f"{MARK[m]} {t}".strip() for m, t in cell["segs"]).replace("|", "\\|")
                out.append(f"| **{cell['label']}** | {text} |")
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUT}")
