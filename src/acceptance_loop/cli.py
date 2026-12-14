"""Command line interface for the acceptance loop.

Exit codes are part of the interface and are meant to be consumed by both humans
and agents:

* ``0`` — success, or the latest check run passed (for ``status`` / ``done``).
* ``1`` — the latest check run failed, or the completion gate refused the run.
* ``2`` — the contract is missing, invalid, or a command could not be run.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import contract as contract_mod
from . import evidence as evidence_mod
from . import manifest as manifest_mod
from . import verifier
from .contract import semantic_hash
from .util import append_jsonl, read_jsonl, stamp, utc_now, write_text

EXIT_OK = 0
EXIT_FAIL = 1
EXIT_ERROR = 2


def _contract_path(args: argparse.Namespace) -> Path:
    return Path(args.contract).expanduser().resolve()


def _root(args: argparse.Namespace, contract_path: Path) -> Path:
    if getattr(args, "root", None):
        return Path(args.root).expanduser().resolve()
    return contract_path.parent


def _latest_check_pointer(contract_path: Path) -> Optional[Dict[str, Any]]:
    pointer = contract_path.parent / ".accept" / "latest_check.json"
    if not pointer.exists():
        return None
    try:
        return json.loads(pointer.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _latest_check(contract_path: Path) -> Optional[Dict[str, Any]]:
    pointer = _latest_check_pointer(contract_path)
    if pointer is None:
        return None
    run_dir = Path(pointer.get("dir", ""))
    checks = run_dir / "checks.json"
    if not checks.exists():
        return None
    try:
        return json.loads(checks.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _print_failures(failures: List[Dict[str, Any]]) -> None:
    for record in failures:
        detail = record.get("detail") or record.get("error") or "no detail recorded"
        print(f"  - {record.get('id')} {record.get('title')}: {detail}", file=sys.stderr)


def cmd_init(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    if path.exists() and not args.force:
        print(f"contract already exists: {path} (pass --force to overwrite)", file=sys.stderr)
        return EXIT_ERROR

    criteria: List[Dict[str, Any]] = []
    if args.criteria:
        try:
            criteria = json.loads(args.criteria)
        except json.JSONDecodeError as exc:
            print(f"--criteria is not valid JSON: {exc}", file=sys.stderr)
            return EXIT_ERROR
    if args.criteria_file:
        try:
            criteria = json.loads(Path(args.criteria_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"cannot read --criteria-file: {exc}", file=sys.stderr)
            return EXIT_ERROR

    contract = contract_mod.new_contract(args.task or "Untitled task", args.id or "TASK-001")
    contract["criteria"] = criteria
    if args.unverified:
        contract["unverified"] = [item.strip() for item in args.unverified.split(",") if item.strip()]
    if args.note:
        contract["notes"] = args.note

    problems = contract_mod.validate(contract)
    if problems:
        for problem in problems:
            print(f"invalid contract: {problem}", file=sys.stderr)
        return EXIT_ERROR

    contract_mod.save(contract, path)
    root = _root(args, path)
    baseline = manifest_mod.scan(root, contract["scope"])
    manifest_mod.write_manifest(manifest_mod.baseline_path(path), baseline)

    print(
        json.dumps(
            {
                "contract": str(path),
                "baseline_manifest": str(manifest_mod.baseline_path(path)),
                "baseline_files": len(baseline),
                "next": [
                    "fill in criteria (edit the contract or re-run init with --criteria)",
                    "acceptance-loop freeze",
                    "do the work",
                    "acceptance-loop check",
                    "acceptance-loop done",
                    "acceptance-loop evidence",
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    if not path.exists():
        print(f"contract not found: {path}", file=sys.stderr)
        return EXIT_ERROR
    contract = contract_mod.load(path)
    problems = contract_mod.validate(contract)
    if problems:
        for problem in problems:
            print(f"invalid: {problem}", file=sys.stderr)
        return EXIT_FAIL
    print(f"valid: {path} (hash {semantic_hash(contract)[:12]})")
    return EXIT_OK


def cmd_freeze(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    contract = contract_mod.load(path)
    problems = contract_mod.validate(contract)
    if problems:
        for problem in problems:
            print(f"invalid: {problem}", file=sys.stderr)
        return EXIT_ERROR
    if contract.get("frozen"):
        print(f"contract {path} is already frozen (hash {semantic_hash(contract)[:12]})")
        return EXIT_OK
    contract_mod.freeze(contract, path, reason=args.reason or "")
    print(f"frozen: {path} (hash {semantic_hash(contract)[:12]})")
    print("the contract is now the definition of done; change it only with `acceptance-loop amend`")
    return EXIT_OK


def cmd_amend(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    contract = contract_mod.load(path)
    if not args.reason:
        print("--reason is required so the amendment is auditable", file=sys.stderr)
        return EXIT_ERROR
    if not contract.get("frozen"):
        print("contract is not frozen; nothing to amend", file=sys.stderr)
        return EXIT_ERROR
    contract_mod.amend(contract, path, reason=args.reason, note=args.note or "")
    print(f"amended: {path} (now unfrozen; re-run `freeze` before checking)")
    return EXIT_OK


def cmd_check(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    if not path.exists():
        print(f"contract not found: {path}", file=sys.stderr)
        return EXIT_ERROR
    contract = contract_mod.load(path)
    problems = contract_mod.validate(contract)
    if problems:
        for problem in problems:
            print(f"invalid: {problem}", file=sys.stderr)
        return EXIT_ERROR
    if not contract.get("frozen") and not args.allow_unfrozen:
        print(
            "contract is not frozen; refusing to check.\n"
            "run `acceptance-loop freeze` (or pass --allow-unfrozen to check anyway)",
            file=sys.stderr,
        )
        return EXIT_ERROR

    root = _root(args, path)
    out_dir = Path(args.out_dir) if args.out_dir else path.parent / "evidence" / "runs" / stamp()
    run = verifier.run_criteria(
        contract,
        root,
        contract_path=path,
        out_dir=out_dir,
        timeout=args.timeout,
    )

    write_text(
        path.parent / ".accept" / "latest_check.json",
        json.dumps(
            {
                "run_id": run["run_id"],
                "dir": str(out_dir),
                "verdict": run["verdict"],
                "finished_at": run["finished_at"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )

    if args.json:
        print(json.dumps(run, ensure_ascii=False, indent=2))
    else:
        print(f"check run {run['run_id']} — verdict: {str(run['verdict']).upper()}")
        print(
            f"  passed {run['summary']['passed']}/{run['summary']['total']}"
            f" (failed {run['summary']['failed']}, errors {run['summary']['errors']})"
        )
        print(f"  evidence: {out_dir}")
        if run["blocking_failures"]:
            print("  blocking failures:", file=sys.stderr)
            _print_failures(run["blocking_failures"])
    return EXIT_OK if run["verdict"] == verifier.PASS else EXIT_FAIL


def cmd_status(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    run = _latest_check(path)
    if run is None:
        print("no check run found; run `acceptance-loop check` first", file=sys.stderr)
        return EXIT_ERROR
    if args.json:
        print(json.dumps(run, ensure_ascii=False, indent=2))
    else:
        print(f"latest check {run['run_id']} — verdict: {str(run['verdict']).upper()}")
        print(
            f"  passed {run['summary']['passed']}/{run['summary']['total']}"
            f" (failed {run['summary']['failed']}, errors {run['summary']['errors']})"
        )
        if run["blocking_failures"]:
            print("  blocking failures:", file=sys.stderr)
            _print_failures(run["blocking_failures"])
    return EXIT_OK if run["verdict"] == verifier.PASS else EXIT_FAIL


def cmd_done(args: argparse.Namespace) -> int:
    """The completion gate: a run is done only when the evidence says so."""
    path = _contract_path(args)
    run = _latest_check(path)
    if run is None:
        print("no check run found; run `acceptance-loop check` first", file=sys.stderr)
        return EXIT_ERROR
    if run["verdict"] != verifier.PASS:
        print("not done: the latest check run did not pass.", file=sys.stderr)
        print("the agent does not decide completion; the recorded evidence does.", file=sys.stderr)
        _print_failures(run["blocking_failures"])
        print("fix the blocking criteria, re-run `acceptance-loop check`, then retry `done`.", file=sys.stderr)
        return EXIT_FAIL
    if args.json:
        print(json.dumps({"done": True, "run_id": run["run_id"], "verdict": run["verdict"]}, ensure_ascii=False))
    else:
        print(f"done: {run['run_id']} passed every blocking criterion.")
        print("next: `acceptance-loop evidence` to emit the reviewable evidence pack.")
    return EXIT_OK


def cmd_checkpoint(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    contract = contract_mod.load(path)
    scope = contract.get("scope") or {}
    root = _root(args, path)
    files = manifest_mod.iter_files(root, scope.get("allow") or [], scope.get("deny") or [])

    snap_dir = path.parent / ".accept" / "snapshots" / stamp()
    copied: List[str] = []
    for source in files:
        rel = source.resolve().relative_to(root.resolve()).as_posix()
        target = snap_dir / Path(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied.append(rel)

    git_ref = ""
    git = shutil.which("git")
    if git:
        try:
            proc = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=str(root),
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                git_ref = proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            git_ref = ""

    snapshot = {
        "created_at": utc_now(),
        "dir": str(snap_dir),
        "files": copied,
        "git_ref": git_ref,
        "note": args.note or "",
    }
    write_text(
        path.parent / ".accept" / "snapshot.json",
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
    )
    print(
        json.dumps(
            {
                "snapshot": str(snap_dir),
                "files": len(copied),
                "git_ref": git_ref or "unavailable (git not installed or not a repository)",
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return EXIT_OK


def cmd_evidence(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    if not path.exists():
        print(f"contract not found: {path}", file=sys.stderr)
        return EXIT_ERROR
    contract = contract_mod.load(path)

    if args.run:
        run_dir = Path(args.run).expanduser().resolve()
    else:
        pointer = _latest_check_pointer(path)
        if pointer is None:
            print("no check run found; run `acceptance-loop check` first", file=sys.stderr)
            return EXIT_ERROR
        run_dir = Path(pointer["dir"])
    checks = run_dir / "checks.json"
    if not checks.exists():
        print(f"no checks.json in {run_dir}", file=sys.stderr)
        return EXIT_ERROR
    run = json.loads(checks.read_text(encoding="utf-8"))
    run["check_run_id"] = run.get("run_id")

    out_dir = Path(args.out).expanduser().resolve() if args.out else path.parent / "evidence"
    payload = evidence_mod.assemble(
        contract,
        run,
        root=_root(args, path),
        contract_path=path,
        out_dir=out_dir,
        usage_path=path.parent / ".accept" / "usage.jsonl",
        snapshot_path=path.parent / ".accept" / "snapshot.json",
    )
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"evidence pack written: {out_dir / 'EVIDENCE.md'}")
        print(f"verdict: {str(payload.get('verdict')).upper()} · changed files: {len(payload['changes'].get('changed') or [])}")
    return EXIT_OK if payload.get("verdict") == verifier.PASS else EXIT_FAIL


def cmd_usage(args: argparse.Namespace) -> int:
    path = _contract_path(args)
    record: Dict[str, Any] = {"ts": utc_now()}
    if args.model:
        record["model"] = args.model
    if args.tokens_input is not None:
        record["tokens_input"] = args.tokens_input
    if args.tokens_output is not None:
        record["tokens_output"] = args.tokens_output
    if args.cost is not None:
        record["cost"] = args.cost
    if args.note:
        record["note"] = args.note
    append_jsonl(path.parent / ".accept" / "usage.jsonl", record)
    print(json.dumps(record, ensure_ascii=False))
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument("--contract", default="acceptance.json", help="path to the acceptance contract (default: acceptance.json)")
    parent.add_argument("--root", help="workspace root to check and scan (default: the contract's directory)")

    parser = argparse.ArgumentParser(
        prog="acceptance-loop",
        description="Freeze an acceptance contract, verify only by evidence, and emit a reviewable evidence pack.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("init", parents=[parent], help="create a contract and capture the pre-work baseline manifest")
    p.add_argument("--task", help="what the work is supposed to achieve")
    p.add_argument("--id", help="contract id (default TASK-001)")
    p.add_argument("--criteria", help="criteria as a JSON array")
    p.add_argument("--criteria-file", help="read criteria from a JSON file")
    p.add_argument("--unverified", help="comma-separated list of things this run will not verify")
    p.add_argument("--note", help="free-form note stored in the contract")
    p.add_argument("--force", action="store_true", help="overwrite an existing contract")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("validate", parents=[parent], help="check the contract for structural problems")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("freeze", parents=[parent], help="lock the contract as the definition of done")
    p.add_argument("--reason", help="why the contract is being frozen")
    p.set_defaults(func=cmd_freeze)

    p = sub.add_parser("amend", parents=[parent], help="change a frozen contract; the reason is required and audited")
    p.add_argument("--reason", required=True, help="why the contract is being amended")
    p.add_argument("--note", help="free-form note about the amendment")
    p.set_defaults(func=cmd_amend)

    p = sub.add_parser("check", parents=[parent], help="run every criterion and record the evidence")
    p.add_argument("--out-dir", help="where to write the check run (default: evidence/runs/<timestamp>)")
    p.add_argument("--timeout", type=int, default=60, help="per-command timeout in seconds (default: 60)")
    p.add_argument("--allow-unfrozen", action="store_true", help="check anyway even though the contract is not frozen")
    p.add_argument("--json", action="store_true", help="print the full check run as JSON")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("status", parents=[parent], help="read the verdict of the latest check run")
    p.add_argument("--json", action="store_true", help="print the full check run as JSON")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("done", parents=[parent], help="completion gate: refuses unless the latest check run passed")
    p.add_argument("--json", action="store_true", help="print a JSON result")
    p.set_defaults(func=cmd_done)

    p = sub.add_parser("checkpoint", parents=[parent], help="snapshot in-scope files as a rollback anchor")
    p.add_argument("--note", help="free-form note stored with the snapshot")
    p.set_defaults(func=cmd_checkpoint)

    p = sub.add_parser("evidence", parents=[parent], help="assemble the reviewable evidence pack")
    p.add_argument("--run", help="check run directory to use (default: the latest)")
    p.add_argument("--out", help="output directory (default: <contract dir>/evidence)")
    p.add_argument("--json", action="store_true", help="print the evidence payload as JSON")
    p.set_defaults(func=cmd_evidence)

    p = sub.add_parser("usage", parents=[parent], help="record model usage so the pack can report cost")
    p.add_argument("--model")
    p.add_argument("--tokens-input", type=int)
    p.add_argument("--tokens-output", type=int)
    p.add_argument("--cost", type=float)
    p.add_argument("--note")
    p.set_defaults(func=cmd_usage)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except json.JSONDecodeError as exc:
        print(f"error: invalid JSON: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
