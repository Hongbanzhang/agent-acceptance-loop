"""Assemble the evidence pack: a reviewable record of what was done and how it
was verified.

The pack answers four questions a reviewer actually asks:

1. What exactly did this run claim to do? (the frozen contract)
2. What did it actually touch? (the change manifest)
3. How was each claim checked, and what did the check see? (criteria evidence)
4. What is *not* verified, and how do I roll back if it is wrong?
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import manifest as manifest_mod
from .contract import audit_trail, semantic_hash
from .util import md_cell, read_jsonl, utc_now, write_text


def assemble(
    contract: Dict[str, Any],
    run: Dict[str, Any],
    *,
    root: Path,
    contract_path: Path,
    out_dir: Path,
    usage_path: Optional[Path] = None,
    snapshot_path: Optional[Path] = None,
) -> Dict[str, Any]:
    root = Path(root)
    contract_path = Path(contract_path)
    out_dir = Path(out_dir)
    scope = contract.get("scope") or {}

    changes = manifest_mod.compute_changes(root, scope, contract_path)
    usage = read_jsonl(usage_path) if usage_path else []
    checkpoint: Dict[str, Any] = {}
    if snapshot_path and Path(snapshot_path).exists():
        try:
            checkpoint = json.loads(Path(snapshot_path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            checkpoint = {}

    payload: Dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": utc_now(),
        "contract_id": contract.get("id"),
        "task": contract.get("task"),
        "contract_hash": semantic_hash(contract),
        "frozen": bool(contract.get("frozen")),
        "root": str(root.resolve()),
        "check_run_id": run.get("run_id"),
        "verdict": run.get("verdict"),
        "scope": scope,
        "changes": changes,
        "criteria": run.get("criteria") or [],
        "blocking_failures": run.get("blocking_failures") or [],
        "unverified": list(contract.get("unverified") or []),
        "usage": usage,
        "checkpoint": checkpoint,
        "audit": audit_trail(contract_path),
    }

    write_text(out_dir / "evidence.json", json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    write_text(out_dir / "EVIDENCE.md", render_evidence_md(payload))
    return payload


def render_evidence_md(payload: Dict[str, Any]) -> str:
    verdict = str(payload.get("verdict") or "unknown").upper()
    changes = payload.get("changes") or {}
    lines: List[str] = [
        f"# Acceptance evidence — {payload.get('contract_id')}",
        "",
        f"**Task**: {payload.get('task')}",
        "",
        f"**Verdict**: **{verdict}**",
        "",
        f"- Contract hash: `{payload.get('contract_hash', '')[:16]}` (frozen: {str(payload.get('frozen')).lower()})",
        f"- Generated: {payload.get('generated_at')}",
        f"- Workspace root: `{payload.get('root')}`",
        f"- Check run: `{payload.get('check_run_id', 'n/a')}`",
        "",
        "## 1. Verdict",
        "",
    ]

    blocking = payload.get("blocking_failures") or []
    if verdict == "PASS":
        lines.append("All blocking acceptance criteria passed on the recorded check run.")
    else:
        lines.append(f"The recorded check run did **not** pass. {len(blocking)} blocking criterion/criteria failed:")
        lines.append("")
        for record in blocking:
            detail = record.get("detail") or record.get("error") or "no detail recorded"
            lines.append(f"- **{record.get('id')}** {record.get('title')} — {detail}")
        if not blocking:
            lines.append("- No blocking failures were recorded, but the verdict was not PASS; inspect the criteria table.")
    lines.append("")

    lines += [
        "## 2. Scope and containment",
        "",
        "| Item | Value |",
        "|---|---|",
        f"| Baseline manifest | {'available' if changes.get('baseline_available') else 'missing — run `init` before work starts'} |",
        f"| Files added | {len(changes.get('added') or [])} |",
        f"| Files removed | {len(changes.get('removed') or [])} |",
        f"| Files modified | {len(changes.get('modified') or [])} |",
        f"| Total changed files | {len(changes.get('changed') or [])} |",
        f"| Approximate line churn | {changes.get('total_line_delta') if changes.get('total_line_delta') is not None else 'n/a'}"
        f"{' (approximate)' if changes.get('line_delta_approximated') else ''} |",
        "",
    ]
    changed = changes.get("changed") or []
    if changed:
        lines.append("Changed files:")
        lines.append("")
        for rel in changed[:50]:
            lines.append(f"- `{rel}`")
        if len(changed) > 50:
            lines.append(f"- ... and {len(changed) - 50} more")
        lines.append("")

    lines += [
        "## 3. Criteria results",
        "",
        "| ID | Title | Kind | Status | Duration | Detail |",
        "|---|---|---|---|---|---|",
    ]
    for record in payload.get("criteria") or []:
        detail = record.get("detail") or record.get("error") or ""
        lines.append(
            "| {id} | {title} | {kind} | {status} | {ms} ms | {detail} |".format(
                id=record.get("id"),
                title=md_cell(record.get("title")),
                kind=record.get("kind"),
                status=record.get("status"),
                ms=record.get("duration_ms"),
                detail=md_cell(detail),
            )
        )
    lines.append("")

    lines += ["## 4. Evidence excerpts", ""]
    any_excerpt = False
    for record in payload.get("criteria") or []:
        tail_text = record.get("output_tail") or ""
        if not tail_text:
            continue
        any_excerpt = True
        lines.append(f"### {record.get('id')} — {record.get('title')}")
        lines.append("")
        lines.append("```text")
        lines.append(tail_text.strip())
        lines.append("```")
        if record.get("output_path"):
            lines.append("")
            lines.append(f"Full output: `{record['output_path']}`")
        lines.append("")
    if not any_excerpt:
        lines.append("No command output was captured for this run (file and scope criteria do not produce output).")
        lines.append("")

    checkpoint = payload.get("checkpoint") or {}
    lines += ["## 5. Checkpoint and rollback", ""]
    if checkpoint:
        lines.append(f"- Snapshot: `{checkpoint.get('dir', 'n/a')}` created {checkpoint.get('created_at', 'n/a')}")
        lines.append(f"- Files captured: {len(checkpoint.get('files') or [])}")
        if checkpoint.get("git_ref"):
            lines.append(f"- Git anchor: `{checkpoint['git_ref']}`")
        lines.append("")
        lines.append("To roll back, restore the captured files from the snapshot directory.")
    else:
        lines.append("No checkpoint was taken. Run `acceptance-loop checkpoint` before making changes to get a rollback anchor.")
    lines.append("")

    usage = payload.get("usage") or []
    lines += ["## 6. Cost and usage", ""]
    if usage:
        lines.append("| Time | Model | Input tokens | Output tokens | Cost | Note |")
        lines.append("|---|---|---|---|---|---|")
        for entry in usage[-20:]:
            lines.append(
                "| {ts} | {model} | {tin} | {tout} | {cost} | {note} |".format(
                    ts=entry.get("ts", ""),
                    model=md_cell(entry.get("model", "")),
                    tin=entry.get("tokens_input", ""),
                    tout=entry.get("tokens_output", ""),
                    cost=entry.get("cost", ""),
                    note=md_cell(entry.get("note", "")),
                )
            )
    else:
        lines.append("No usage records were supplied. Run `acceptance-loop usage` after each model call to make the pack auditable.")
    lines.append("")

    unverified = payload.get("unverified") or []
    lines += ["## 7. Not verified / residual risk", ""]
    if unverified:
        for item in unverified:
            lines.append(f"- {item}")
    else:
        lines.append("- None declared in the contract.")
    lines.append("")

    audit = payload.get("audit") or []
    lines += ["## Appendix: contract audit trail", ""]
    if audit:
        lines.append("| Time | Action | Contract | Hash / reason |")
        lines.append("|---|---|---|---|")
        for entry in audit:
            lines.append(
                "| {ts} | {action} | {cid} | {detail} |".format(
                    ts=entry.get("ts", ""),
                    action=entry.get("action", ""),
                    cid=entry.get("contract_id", ""),
                    detail=md_cell(entry.get("hash") or entry.get("hash_before") or entry.get("reason") or ""),
                )
            )
    else:
        lines.append("No freeze or amendment was recorded.")
    lines.append("")

    lines += [
        "## Reproduce",
        "",
        "```sh",
        "acceptance-loop check   # re-run every criterion against this contract",
        "acceptance-loop status  # read the verdict of the latest run",
        "acceptance-loop done    # the completion gate; refuses a non-passing run",
        "```",
        "",
        "Verdict is derived only from recorded check results. A claim in the transcript is not evidence.",
        "",
    ]
    return "\n".join(lines)
