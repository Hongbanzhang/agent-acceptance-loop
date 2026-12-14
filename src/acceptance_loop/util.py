"""Shared helpers: hashing, credential redaction, JSONL logs, bounded text.

Everything in this package is standard library only, so the tool can be
installed and run anywhere Python 3.9+ is available.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Patterns that mask values which look like credentials in captured output.
# The evidence pack is meant to be shareable, so captured command output is
# redacted before it is written anywhere.
REDACTION_PATTERNS = (
    re.compile(
        r"(?i)\b(api[_-]?key|apikey|token|secret|password|passwd|pwd|bearer|authorization|access[_-]?key)"
        r"(\s*[=:]\s*)([^\s,;\"'}\]]+)"
    ),
    re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,})\b"),
    re.compile(r"\b(AKIA[0-9A-Z]{12,})\b"),
    re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{10,})\b"),
)


def utc_now() -> str:
    """Current UTC time as an ISO-8601 string with a ``Z`` suffix."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def stamp() -> str:
    """A compact, filesystem-safe UTC timestamp used for run and snapshot dirs."""
    return utc_now().replace("-", "").replace(":", "").replace(".", "").lower()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json(value: Any) -> str:
    """Stable serialisation used for contract hashing."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def short(digest: str, length: int = 12) -> str:
    return (digest or "")[:length]


def redact(text: str) -> str:
    """Mask credential-like values in captured text."""
    if not text:
        return text

    def _sub(match: re.Match) -> str:
        if match.lastindex and match.lastindex >= 2 and match.group(2) is not None:
            return f"{match.group(1)}{match.group(2)}***"
        return "***"

    out = text
    for pattern in REDACTION_PATTERNS:
        out = pattern.sub(_sub, out)
    return out


def tail(text: str, limit: int = 2000) -> str:
    """Return the last ``limit`` characters, marking the omission explicitly."""
    if not text:
        return ""
    if len(text) <= limit:
        return text
    omitted = len(text) - limit
    return f"...[{omitted} chars omitted]...\n{text[-limit:]}"


def count_lines(path: Path) -> Optional[int]:
    """Line count, or ``None`` for binary or unreadable files."""
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(8192)
    except OSError:
        return None
    if b"\x00" in head:
        return None
    try:
        with Path(path).open("r", encoding="utf-8", errors="replace") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return None


def append_jsonl(path: Path, record: Dict[str, Any]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    records: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return records


def write_text(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def read_text(path: Path) -> str:
    return Path(path).read_text(encoding="utf-8")


def rel_posix(path: Path, root: Path) -> str:
    """Path relative to ``root`` using forward slashes, for stable evidence."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


def md_cell(text: Any, limit: int = 200) -> str:
    """Escape a value so it survives inside a Markdown table cell."""
    flat = " ".join(str(text or "").split())
    return flat.replace("|", "\\|")[:limit]
