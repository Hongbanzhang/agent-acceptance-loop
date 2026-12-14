"""The acceptance contract: a frozen, machine-checkable definition of "done".

The contract is the single source of truth for what counts as finished. It is
deliberately small and boring: a list of criteria that a machine can evaluate,
a scope that bounds what the work may touch, and an explicit list of things the
agent chose *not* to verify.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from .util import append_jsonl, canonical_json, read_jsonl, sha256_text, utc_now

SCHEMA_VERSION = "1.0"

#: Criteria kinds the verifier implements.
CRITERIA_KINDS = (
    "command",
    "command_output",
    "file_exists",
    "file_absent",
    "file_content",
    "scope_containment",
)


def new_contract(task: str, contract_id: str = "TASK-001") -> Dict[str, Any]:
    """A valid starting contract with an empty criterion list."""
    return {
        "schema_version": SCHEMA_VERSION,
        "id": contract_id,
        "task": task,
        "created_at": utc_now(),
        "frozen": False,
        "stop_on_fail": True,
        "scope": {
            "allow": [],
            "deny": [],
            "max_files_changed": 0,
            "max_changed_lines": 0,
        },
        "criteria": [],
        "unverified": [],
        "notes": "",
    }


def validate(contract: Dict[str, Any]) -> List[str]:
    """Return a list of problems; an empty list means the contract is usable."""
    problems: List[str] = []
    if not isinstance(contract, dict):
        return ["contract must be a JSON object"]

    if contract.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION!r}")
    if not str(contract.get("id", "")).strip():
        problems.append("id is required")
    if not str(contract.get("task", "")).strip():
        problems.append("task is required")

    scope = contract.get("scope")
    if scope is None:
        scope = {}
    if not isinstance(scope, dict):
        problems.append("scope must be an object")
        scope = {}
    for key in ("max_files_changed", "max_changed_lines"):
        value = scope.get(key, 0)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            problems.append(f"scope.{key} must be a non-negative integer")
    for key in ("allow", "deny"):
        value = scope.get(key, [])
        if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
            problems.append(f"scope.{key} must be a list of strings")

    criteria = contract.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        problems.append("criteria must be a non-empty list")
        criteria = []
    seen: set = set()
    for index, criterion in enumerate(criteria):
        where = f"criteria[{index}]"
        if not isinstance(criterion, dict):
            problems.append(f"{where} must be an object")
            continue
        kind = criterion.get("kind")
        cid = criterion.get("id")
        if kind not in CRITERIA_KINDS:
            problems.append(f"{where}.kind must be one of: {', '.join(CRITERIA_KINDS)}")
        if not cid:
            problems.append(f"{where}.id is required")
        elif cid in seen:
            problems.append(f"{where}.id {cid!r} is duplicated")
        else:
            seen.add(cid)
        if kind in ("command", "command_output") and not criterion.get("command"):
            problems.append(f"{where} ({cid}): command is required for kind={kind}")
        if kind == "command" and criterion.get("expect"):
            import re

            if not re.fullmatch(r"exit\s+\d+", str(criterion["expect"]).strip(), flags=re.IGNORECASE):
                problems.append(f"{where} ({cid}): expect must look like 'exit <n>' for kind=command")
        if kind == "command_output" and not criterion.get("expect"):
            problems.append(f"{where} ({cid}): expect (a regular expression) is required for kind=command_output")
        if kind in ("file_exists", "file_absent", "file_content") and not criterion.get("pattern"):
            problems.append(f"{where} ({cid}): pattern is required for kind={kind}")
        if kind == "file_content" and not criterion.get("expect"):
            problems.append(f"{where} ({cid}): expect (a regular expression) is required for kind=file_content")

    if not isinstance(contract.get("unverified", []), list):
        problems.append("unverified must be a list of strings")
    if not isinstance(contract.get("stop_on_fail", True), bool):
        problems.append("stop_on_fail must be a boolean")
    return problems


def semantic_hash(contract: Dict[str, Any]) -> str:
    """Hash the parts of the contract that define the work.

    Metadata such as ``frozen``, ``created_at`` and ``amend_log`` is excluded so
    that freezing or amending does not silently change what the contract says.
    """
    parts = {
        "schema_version": contract.get("schema_version"),
        "id": contract.get("id"),
        "task": contract.get("task"),
        "stop_on_fail": contract.get("stop_on_fail", True),
        "scope": contract.get("scope") or {},
        "criteria": contract.get("criteria") or [],
    }
    return sha256_text(canonical_json(parts))


def load(path: Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save(contract: Dict[str, Any], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(contract, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _audit_path(path: Path) -> Path:
    return Path(path).resolve().parent / ".accept" / "audit.jsonl"


def audit_trail(path: Path, limit: int = 50) -> List[Dict[str, Any]]:
    return read_jsonl(_audit_path(path))[-limit:]


def freeze(contract: Dict[str, Any], path: Path, reason: str = "") -> Dict[str, Any]:
    """Mark the contract frozen and record the action in the audit trail."""
    append_jsonl(
        _audit_path(path),
        {
            "ts": utc_now(),
            "action": "freeze",
            "contract_id": contract.get("id"),
            "hash": semantic_hash(contract),
            "reason": reason,
        },
    )
    contract["frozen"] = True
    contract["frozen_at"] = utc_now()
    save(contract, path)
    return contract


def amend(contract: Dict[str, Any], path: Path, reason: str, note: str = "") -> Dict[str, Any]:
    """Unfreeze and change the contract, recording why in the audit trail.

    Amending is allowed, but never silently: every amendment lands in
    ``.accept/audit.jsonl`` and is included in the evidence pack.
    """
    append_jsonl(
        _audit_path(path),
        {
            "ts": utc_now(),
            "action": "amend",
            "contract_id": contract.get("id"),
            "hash_before": semantic_hash(contract),
            "reason": reason,
            "note": note,
        },
    )
    contract["frozen"] = False
    contract["amended_at"] = utc_now()
    contract.setdefault("amend_log", []).append(
        {"at": contract["amended_at"], "reason": reason, "note": note}
    )
    save(contract, path)
    return contract
