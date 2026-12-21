"""Shared helpers: walk a folder safely and mask anything that looks like personal data or a secret."""

from __future__ import annotations

import os
import re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", "vendor", ".terraform"}
TEXT_EXT = {".py", ".go", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".rb", ".json", ".yaml", ".yml",
            ".toml", ".tf", ".mustache", ".env", ".example", ".cfg", ".ini", ".sql", ".md", ".sh"}
MAX_BYTES = 1_000_000

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"\+?\d[\d\s().-]{8,}\d")
LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9+/=_-]{24,}")


def iter_files(root: str):
    """Yields (path, relative path) for text files under root, skipping big files and vendored folders."""
    root_p = Path(root).expanduser()
    for dirpath, dirnames, filenames in os.walk(root_p):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            if p.suffix.lower() not in TEXT_EXT and not fn.startswith(".env") and fn != "Dockerfile":
                continue
            try:
                if p.stat().st_size > MAX_BYTES:
                    continue
            except OSError:
                continue
            yield p, str(p.relative_to(root_p))


def read_lines(path: Path):
    try:
        return path.read_text(errors="replace").splitlines()
    except OSError:
        return []


def mask(line: str) -> str:
    """Hides emails, phone numbers and long tokens before a line is shown or stored."""
    line = EMAIL_RE.sub("[email]", line)
    line = PHONE_RE.sub("[number]", line)
    line = LONG_TOKEN_RE.sub("[token]", line)
    line = line.strip()
    return line[:160] + ("…" if len(line) > 160 else "")


def repo_label(root: str) -> str:
    """Short name for a repo folder. '.../agent-factory-audit-123/repo' becomes 'agent-factory-audit-123'."""
    parts = Path(root).expanduser().parts
    return parts[-2] if parts[-1] in ("repo", "src") and len(parts) > 1 else parts[-1]
