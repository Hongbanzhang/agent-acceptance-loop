"""File manifests and change detection.

Change detection is intentionally independent of git. The baseline manifest is
written when the contract is created (the "before" state) and the current state
is recomputed on demand, so ``evidence`` can report exactly what the work
touched even in a directory that is not a repository. When git is available the
checkpoint command records the commit as an extra anchor.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from .util import count_lines, rel_posix, sha256_file, write_text

#: Directories that are never scanned, so evidence stays about the work.
IGNORED_DIRS = frozenset(
    {
        ".accept",
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "dist",
        "build",
        ".idea",
        ".vscode",
        "evidence",
        ".next",
        ".cache",
    }
)


def _matches(relpath: str, patterns: List[str]) -> bool:
    """Prefix match on a forward-slashed relative path."""
    for pattern in patterns or []:
        trimmed = pattern.strip().replace("\\", "/").rstrip("/")
        if not trimmed:
            continue
        if relpath == trimmed or relpath.startswith(trimmed + "/"):
            return True
    return False


def iter_files(root: Path, allow: List[str], deny: List[str]) -> List[Path]:
    root = Path(root)
    files: List[Path] = []
    if not root.exists():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = rel_posix(path, root)
        parts = rel.split("/")[:-1]
        if any(part in IGNORED_DIRS for part in parts):
            continue
        if _matches(rel, deny or []):
            continue
        if allow and not _matches(rel, allow):
            continue
        files.append(path)
    return files


def scan(root: Path, scope: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Hash every in-scope file, keyed by relative path."""
    root = Path(root)
    allow = (scope or {}).get("allow") or []
    deny = (scope or {}).get("deny") or []
    result: Dict[str, Dict[str, Any]] = {}
    for path in iter_files(root, allow, deny):
        rel = rel_posix(path, root)
        result[rel] = {"sha256": sha256_file(path), "lines": count_lines(path)}
    return result


def diff_manifests(before: Dict[str, Dict[str, Any]], after: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    before_keys, after_keys = set(before), set(after)
    added = sorted(after_keys - before_keys)
    removed = sorted(before_keys - after_keys)
    modified = sorted(
        key for key in before_keys & after_keys if before[key].get("sha256") != after[key].get("sha256")
    )
    changed = sorted(set(added + removed + modified))
    line_delta = 0
    approximated = False
    for key in changed:
        old_lines = before.get(key, {}).get("lines")
        new_lines = after.get(key, {}).get("lines")
        if old_lines is None or new_lines is None:
            approximated = True
            continue
        line_delta += abs(new_lines - old_lines)
    if added or removed:
        # Deletions and additions are counted by line delta, which is an
        # approximation: a rewritten file can hide its true churn.
        approximated = True
    return {
        "added": added,
        "removed": removed,
        "modified": modified,
        "changed": changed,
        "total_line_delta": line_delta,
        "line_delta_approximated": approximated,
    }


def baseline_path(contract_path: Path) -> Path:
    return Path(contract_path).resolve().parent / ".accept" / "manifest.baseline.json"


def write_manifest(path: Path, data: Dict[str, Any]) -> None:
    write_text(Path(path), json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def read_manifest(path: Path) -> Optional[Dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def compute_changes(
    root: Path,
    scope: Dict[str, Any],
    contract_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Compare the current tree against the baseline captured at ``init``."""
    baseline = read_manifest(baseline_path(contract_path)) if contract_path else None
    after = scan(root, scope or {})
    if baseline is None:
        return {
            "baseline_available": False,
            "added": sorted(after),
            "removed": [],
            "modified": [],
            "changed": sorted(after),
            "total_line_delta": None,
            "line_delta_approximated": True,
            "note": "no baseline manifest; run `acceptance-loop init` before starting work",
        }
    diff = diff_manifests(baseline, after)
    diff["baseline_available"] = True
    return diff
