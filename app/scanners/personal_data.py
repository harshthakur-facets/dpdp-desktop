"""Personal data scanner: finds personal-data fields and data stores named in code and config.

Output feeds the data map: which repo mentions which kind of personal data, and which
Mongo collections, GridFS buckets and S3 buckets exist.
"""

from __future__ import annotations

import re

from app.scanners.common import iter_files, mask, read_lines, repo_label

FIELD_PATTERNS = {
    "email": r"\b\w*e_?mail\w*\b",
    "phone": r"\b\w*(?:phone|mobile|msisdn)\w*\b",
    "name": r"\b(?:first_?name|last_?name|full_?name|display_?name|firstname|lastname)\b",
    "address": r"\b(?:street|address_line|postal_?code|zip_?code|city)\b",
    "ip_address": r"\b(?:ip_?address|client_ip|remote_addr|x-forwarded-for)\b",
    "linkedin": r"\blinkedin\w*\b",
    "government_id": r"\b(?:aadhaar|pan_?number|passport|ssn)\b",
    "date_of_birth": r"\b(?:dob|date_of_birth|birth_?date)\b",
}
FIELD_RES = {k: re.compile(v, re.I) for k, v in FIELD_PATTERNS.items()}

STORE_PATTERNS = [
    ("mongo_collection", re.compile(r"COLLECTION(?:_NAME)?\s*=\s*[\"'](\w+)[\"']")),
    ("mongo_collection", re.compile(r"collection_name\s*(?::\s*str\s*)?=\s*[\"'](\w+)[\"']")),
    ("mongo_collection", re.compile(r"\.Collection\(\s*\"(\w+)\"")),
    ("mongo_collection", re.compile(r"_db\[\s*[\"'](\w+)[\"']\s*\]")),
    ("gridfs_bucket", re.compile(r"bucket_name\s*=\s*(?:BUCKET_NAME|[\"'](\w+)[\"'])")),
    ("gridfs_bucket", re.compile(r"BUCKET_NAME\s*=\s*[\"'](\w+)[\"']")),
    ("s3_bucket", re.compile(r"\bs3://([\w.-]+)")),
    ("gcs_bucket", re.compile(r"\bgs://([\w.-]+)")),
]


def scan(roots: list[str]) -> dict:
    fields: dict[str, dict[str, int]] = {}   # kind -> {repo-relative file: hits}
    examples: dict[str, list[str]] = {}       # kind -> a few masked example lines
    stores: dict[tuple, set] = {}             # (kind, name) -> files
    files_scanned = 0
    for root in roots:
        for path, rel in iter_files(root):
            files_scanned += 1
            label = f"{repo_label(root)}/{rel}"
            for n, line in enumerate(read_lines(path), 1):
                for kind, rx in FIELD_RES.items():
                    if rx.search(line):
                        fields.setdefault(kind, {})
                        fields[kind][label] = fields[kind].get(label, 0) + 1
                        ex = examples.setdefault(kind, [])
                        if len(ex) < 3:
                            ex.append(f"{label}:{n}  {mask(line)}")
                for kind, rx in STORE_PATTERNS:
                    for m in rx.finditer(line):
                        name = m.group(1)
                        if name:
                            stores.setdefault((kind, name), set()).add(f"{label}:{n}")
    return {
        "files_scanned": files_scanned,
        "fields": [
            {"kind": k, "files": len(v), "hits": sum(v.values()),
             "top_files": sorted(v, key=v.get, reverse=True)[:5], "examples": examples.get(k, [])}
            for k, v in sorted(fields.items(), key=lambda kv: -sum(kv[1].values()))
        ],
        "stores": [
            {"kind": k, "name": n, "where": sorted(w)[:3], "mentions": len(w)}
            for (k, n), w in sorted(stores.items())
        ],
    }
