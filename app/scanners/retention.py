"""Retention checker: finds TTLs, lifecycle rules and purge jobs in code and config,
and compares them with the retention policy.

Policy (from the retention schedule): logs of processing activity need at least 1 year;
security logs 180 days; contact data has no minimum and is deleted on request.
"""

from __future__ import annotations

import re

from app.scanners.common import iter_files, mask, read_lines, repo_label

SIGNALS = re.compile(
    r"expireAfterSeconds|retention_days|retention|ttl\b|TTL|lifecycle|purge_expired|"
    r"noncurrent|versioning|snapshot|max_age|expire_after|delete_many",
    re.I,
)
NUM_UNIT = re.compile(r"(\d+(?:\.\d+)?)\s*(seconds|second|secs|s|minutes|min|m|hours|hour|h|days|day|d|weeks|w|months|years|y)\b", re.I)
LOG_WORDS = re.compile(r"log|audit|trace|event|loki|tempo|telegraf|access", re.I)
UNIT_DAYS = {"s": 1 / 86400, "sec": 1 / 86400, "min": 1 / 1440, "m": 1 / 1440, "h": 1 / 24,
             "d": 1, "w": 7, "mon": 30, "y": 365}


def _to_days(num: str, unit: str) -> float:
    u = unit.lower()
    key = ("mon" if u.startswith("mon") else "min" if u.startswith("min") else
           "sec" if u.startswith("sec") else u[0])
    return float(num) * UNIT_DAYS.get(key, 1)


def _seconds_value(line: str) -> float | None:
    """Reads expireAfterSeconds=N, including simple products like 90 * 24 * 3600."""
    m = re.search(r"expireAfterSeconds\D{0,5}(\d[\d\s*]*)", line)
    if not m:
        return None
    total = 1
    for part in m.group(1).split("*"):
        if part.strip():
            total *= int(part)
    return total / 86400


def scan(roots: list[str]) -> dict:
    rows = []
    for root in roots:
        repo = repo_label(root)
        for path, rel in iter_files(root):
            lines = read_lines(path)
            for n, line in enumerate(lines, 1):
                if not SIGNALS.search(line):
                    continue
                days = _seconds_value(line)
                if days is None:
                    m = NUM_UNIT.search(line)
                    days = _to_days(*m.groups()) if m else None
                context = " ".join(lines[max(0, n - 3): n + 2]) + " " + rel
                is_log = bool(LOG_WORDS.search(context))
                if days is not None and is_log and days < 365:
                    verdict = "below 1-year log minimum"
                elif days is not None and is_log:
                    verdict = "meets 1-year log minimum"
                elif "versioning" in line.lower():
                    verdict = "versioned: check deleted versions expire"
                elif days is None:
                    verdict = "no period found: check by hand"
                else:
                    verdict = "not a log: fine if deletes on request still work"
                rows.append({"where": f"{repo}/{rel}:{n}", "line": mask(line),
                             "days": round(days, 1) if days is not None else None,
                             "looks_like_log": is_log, "verdict": verdict})
    order = {"below 1-year log minimum": 0, "versioned: check deleted versions expire": 1,
             "no period found: check by hand": 2}
    rows.sort(key=lambda r: order.get(r["verdict"], 3))
    return {"findings": rows[:400], "total": len(rows)}
