"""Run acceptance criteria and capture machine-checkable evidence.

The verifier never trusts a claim. Every criterion is executed, its exit code,
duration and bounded output are recorded, and the verdict is derived from those
records alone. A criterion that cannot be evaluated is reported as ``error`` and
counts against the verdict rather than being optimistically skipped.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import manifest as manifest_mod
from .contract import semantic_hash
from .util import append_jsonl, md_cell, redact, rel_posix, tail, utc_now, write_text

PASS = "pass"
FAIL = "fail"
ERROR = "error"

#: Cap for a per-criterion output file, so a noisy command cannot bloat a pack.
MAX_OUTPUT_FILE = 200_000


def run_criteria(
    contract: Dict[str, Any],
    root: Path,
    *,
    contract_path: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    env: Optional[Dict[str, str]] = None,
    timeout: int = 60,
    changes: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    root = Path(root)
    criteria = contract.get("criteria") or []
    if changes is None and any((c or {}).get("kind") == "scope_containment" for c in criteria):
        changes = manifest_mod.compute_changes(root, contract.get("scope") or {}, contract_path)

    run_id = "run-" + utc_now().replace(":", "").replace("-", "").replace(".", "").lower()
    started = utc_now()
    results = [
        _evaluate(
            criterion,
            contract,
            root,
            contract_path=contract_path,
            out_dir=out_dir,
            env=env,
            timeout=timeout,
            changes=changes,
        )
        for criterion in criteria
    ]
    blocking = [r for r in results if r.get("blocking") and r["status"] != PASS]
    errors = [r for r in results if r["status"] == ERROR]
    verdict = PASS if not blocking else FAIL

    run = {
        "run_id": run_id,
        "started_at": started,
        "finished_at": utc_now(),
        "contract_id": contract.get("id"),
        "contract_hash": semantic_hash(contract),
        "root": str(root.resolve()),
        "verdict": verdict,
        "criteria": results,
        "blocking_failures": blocking,
        "errors": errors,
        "summary": {
            "total": len(results),
            "passed": sum(1 for r in results if r["status"] == PASS),
            "failed": sum(1 for r in results if r["status"] == FAIL),
            "errors": len(errors),
        },
    }

    if out_dir is not None:
        out_dir = Path(out_dir)
        write_text(out_dir / "checks.json", json.dumps(run, ensure_ascii=False, indent=2) + "\n")
        write_text(out_dir / "checks.md", render_checks_md(run))
        append_jsonl(
            out_dir / "checks.jsonl",
            {
                "run_id": run_id,
                "started_at": started,
                "finished_at": run["finished_at"],
                "contract_id": run["contract_id"],
                "contract_hash": run["contract_hash"],
                "verdict": verdict,
                "summary": run["summary"],
                "criteria": results,
            },
        )
    return run


def _evaluate(
    criterion: Dict[str, Any],
    contract: Dict[str, Any],
    root: Path,
    *,
    contract_path: Optional[Path],
    out_dir: Optional[Path],
    env: Optional[Dict[str, str]],
    timeout: int,
    changes: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    criterion = criterion or {}
    kind = criterion.get("kind")
    cid = str(criterion.get("id") or "C")
    record: Dict[str, Any] = {
        "id": cid,
        "title": criterion.get("title") or cid,
        "kind": kind,
        "blocking": bool(criterion.get("blocking", True)),
        "weight": criterion.get("weight", 1),
        "status": FAIL,
        "exit_code": None,
        "duration_ms": 0,
        "matched": None,
        "error": None,
        "detail": "",
        "output_tail": "",
        "output_path": None,
    }
    try:
        if kind in ("command", "command_output"):
            _run_command(record, criterion, root, out_dir, env=env, timeout=timeout, mode=kind)
        elif kind in ("file_exists", "file_absent"):
            _check_exists(record, criterion, root, expect=kind == "file_exists")
        elif kind == "file_content":
            _check_content(record, criterion, root)
        elif kind == "scope_containment":
            _check_scope(record, criterion, contract, changes)
        else:
            record["status"] = ERROR
            record["error"] = f"unknown criterion kind {kind!r}"
    except Exception as exc:  # evidence capture must never crash the run itself
        record["status"] = ERROR
        record["error"] = f"{type(exc).__name__}: {exc}"
    return record


def _run_command(
    record: Dict[str, Any],
    criterion: Dict[str, Any],
    root: Path,
    out_dir: Optional[Path],
    *,
    env: Optional[Dict[str, str]],
    timeout: int,
    mode: str,
) -> None:
    command = str(criterion.get("command") or "")
    expect = str(criterion.get("expect") or "exit 0")
    exit_match = re.fullmatch(r"exit\s+(\d+)", expect.strip(), flags=re.IGNORECASE)
    want_exit = int(exit_match.group(1)) if exit_match else 0

    started = time.monotonic()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        record["status"] = ERROR
        record["error"] = f"timed out after {timeout}s"
        record["output_tail"] = tail(
            redact(_as_text(exc.stdout) + "\n[stderr]\n" + _as_text(exc.stderr))
        )
        return
    except OSError as exc:
        record["status"] = ERROR
        record["error"] = f"could not run command: {exc}"
        return

    record["duration_ms"] = int((time.monotonic() - started) * 1000)
    record["exit_code"] = proc.returncode

    stdout = redact(proc.stdout or "")
    stderr = redact(proc.stderr or "")
    combined = stdout if not stderr else f"{stdout}\n[stderr]\n{stderr}"
    record["output_tail"] = tail(combined, limit=int(criterion.get("tail_limit") or 2000))

    if out_dir is not None:
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", record["id"])
        path = Path(out_dir) / "evidence" / f"{safe}.txt"
        write_text(path, combined[:MAX_OUTPUT_FILE])
        record["output_path"] = str(path)

    if mode == "command":
        record["status"] = PASS if proc.returncode == want_exit else FAIL
        if record["status"] == FAIL:
            record["detail"] = f"exit code {proc.returncode}, expected {want_exit}"
    else:
        pattern = str(criterion.get("expect") or "")
        hit = re.search(pattern, combined, flags=re.DOTALL)
        record["matched"] = bool(hit)
        record["status"] = PASS if hit else FAIL
        if not hit:
            record["detail"] = f"pattern {pattern!r} not found in command output"


def _matching_files(root: Path, pattern: str) -> List[str]:
    pattern = str(pattern).replace("\\", "/")
    if any(char in pattern for char in "*?["):
        return [rel_posix(p, root) for p in sorted(root.glob(pattern)) if p.is_file()]
    path = root / pattern
    if path.is_dir():
        return []
    if path.is_file():
        return [rel_posix(path, root)]
    return []


def _check_exists(record: Dict[str, Any], criterion: Dict[str, Any], root: Path, *, expect: bool) -> None:
    pattern = str(criterion.get("pattern") or "")
    matches = _matching_files(root, pattern)
    found = bool(matches)
    record["matched"] = matches
    record["detail"] = f"{len(matches)} file(s) matched {pattern!r}"
    record["status"] = PASS if found == expect else FAIL
    if record["status"] == FAIL:
        record["detail"] += "; expected " + ("a match" if expect else "no match")


def _check_content(record: Dict[str, Any], criterion: Dict[str, Any], root: Path) -> None:
    pattern = str(criterion.get("pattern") or "")
    expect = str(criterion.get("expect") or "")
    mode = str(criterion.get("match") or "any").lower()
    if not expect:
        record["status"] = ERROR
        record["error"] = "expect (a regular expression) is required for kind=file_content"
        return
    files = _matching_files(root, pattern)
    if not files:
        record["status"] = FAIL
        record["detail"] = f"no file matched {pattern!r}"
        return
    hits: List[str] = []
    for rel in files:
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            record["status"] = ERROR
            record["error"] = f"cannot read {rel}: {exc}"
            return
        if re.search(expect, text, flags=re.DOTALL):
            hits.append(rel)
    record["matched"] = hits
    record["detail"] = f"{len(hits)}/{len(files)} file(s) contain the pattern"
    if mode == "all":
        record["status"] = PASS if len(hits) == len(files) else FAIL
    else:
        record["status"] = PASS if hits else FAIL


def _check_scope(
    record: Dict[str, Any],
    criterion: Dict[str, Any],
    contract: Dict[str, Any],
    changes: Optional[Dict[str, Any]],
) -> None:
    scope = contract.get("scope") or {}
    max_files = int(criterion.get("max_files", scope.get("max_files_changed", 0)))
    max_lines = int(criterion.get("max_lines", scope.get("max_changed_lines", 0)))
    changes = changes or {}
    changed = changes.get("changed") or []
    line_delta = changes.get("total_line_delta")

    violations: List[str] = []
    if not changes.get("baseline_available", True):
        violations.append(changes.get("note") or "no baseline manifest")
    if len(changed) > max_files:
        violations.append(f"{len(changed)} changed file(s) exceeds the limit of {max_files}")
    if line_delta is not None and line_delta > max_lines:
        violations.append(f"~{line_delta} changed lines exceeds the limit of {max_lines}")

    record["matched"] = {
        "changed": changed,
        "total_line_delta": line_delta,
        "limits": {"max_files": max_files, "max_lines": max_lines},
    }
    if violations:
        record["status"] = FAIL
        record["detail"] = "; ".join(violations)
    else:
        record["status"] = PASS
        record["detail"] = f"{len(changed)} changed file(s), ~{line_delta} lines, within limits"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def render_checks_md(run: Dict[str, Any]) -> str:
    lines = [
        f"# Check run {run['run_id']}",
        "",
        f"- Verdict: **{str(run['verdict']).upper()}**",
        f"- Contract: `{run['contract_id']}` (hash `{run['contract_hash'][:12]}`)",
        f"- Started: {run['started_at']} · Finished: {run['finished_at']}",
        f"- Root: `{run['root']}`",
        "",
        "| ID | Title | Kind | Status | Duration | Detail |",
        "|---|---|---|---|---|---|",
    ]
    for record in run["criteria"]:
        detail = record.get("detail") or record.get("error") or ""
        lines.append(
            "| {id} | {title} | {kind} | {status} | {ms} ms | {detail} |".format(
                id=record["id"],
                title=md_cell(record["title"]),
                kind=record["kind"],
                status=record["status"],
                ms=record["duration_ms"],
                detail=md_cell(detail),
            )
        )
    lines.append("")
    return "\n".join(lines)
