"""Evidence pack assembly and rendering."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from acceptance_loop import evidence as evidence_mod
from acceptance_loop import manifest as manifest_mod
from acceptance_loop.contract import new_contract
from acceptance_loop.util import append_jsonl


def sample_run(verdict: str = "pass") -> dict:
    return {
        "run_id": "run-test",
        "started_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:00:05Z",
        "contract_id": "T-1",
        "contract_hash": "abc123",
        "root": "/tmp/ws",
        "verdict": verdict,
        "criteria": [
            {
                "id": "C1",
                "title": "tests pass",
                "kind": "command",
                "status": "pass",
                "exit_code": 0,
                "duration_ms": 12,
                "output_tail": "all good",
                "output_path": "/tmp/ws/evidence/C1.txt",
            },
            {
                "id": "C2",
                "title": "scope bounded",
                "kind": "scope_containment",
                "status": "fail",
                "detail": "3 changed file(s) exceeds the limit of 1",
            },
        ],
        "blocking_failures": [] if verdict == "pass" else [{"id": "C2", "title": "scope bounded", "detail": "too many files"}],
        "errors": [],
        "summary": {"total": 2, "passed": 1, "failed": 1, "errors": 0},
    }


class EvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "ws"
        self.root.mkdir()
        (self.root / "app.py").write_text("x = 1\n", encoding="utf-8")
        self.contract_path = self.root / "acceptance.json"
        contract = new_contract("evidence test", "T-1")
        contract["unverified"] = ["visual appearance"]
        contract["criteria"] = [{"id": "C1", "kind": "command", "command": "exit 0"}]
        from acceptance_loop.contract import save

        save(contract, self.contract_path)
        manifest_mod.write_manifest(
            manifest_mod.baseline_path(self.contract_path),
            manifest_mod.scan(self.root, contract["scope"]),
        )

    def assemble(self, run: dict) -> dict:
        out_dir = self.root / "evidence"
        return evidence_mod.assemble(
            json.loads(self.contract_path.read_text(encoding="utf-8")),
            run,
            root=self.root,
            contract_path=self.contract_path,
            out_dir=out_dir,
            usage_path=self.root / ".accept" / "usage.jsonl",
            snapshot_path=self.root / ".accept" / "snapshot.json",
        )

    def test_pack_files_are_written(self) -> None:
        payload = self.assemble(sample_run())
        self.assertTrue((self.root / "evidence" / "EVIDENCE.md").exists())
        self.assertTrue((self.root / "evidence" / "evidence.json").exists())
        self.assertEqual(payload["verdict"], "pass")
        self.assertEqual(payload["contract_id"], "T-1")

    def test_markdown_contains_required_sections(self) -> None:
        self.assemble(sample_run())
        text = (self.root / "evidence" / "EVIDENCE.md").read_text(encoding="utf-8")
        for heading in (
            "## 1. Verdict",
            "## 2. Scope and containment",
            "## 3. Criteria results",
            "## 4. Evidence excerpts",
            "## 5. Checkpoint and rollback",
            "## 6. Cost and usage",
            "## 7. Not verified / residual risk",
            "## Appendix: contract audit trail",
        ):
            self.assertIn(heading, text)
        self.assertIn("**PASS**", text)
        self.assertIn("visual appearance", text)

    def test_failing_verdict_lists_blocking_criteria_first(self) -> None:
        self.assemble(sample_run("fail"))
        text = (self.root / "evidence" / "EVIDENCE.md").read_text(encoding="utf-8")
        self.assertIn("**FAIL**", text)
        self.assertIn("did **not** pass", text)
        self.assertIn("scope bounded", text)

    def test_usage_and_checkpoint_are_included(self) -> None:
        append_jsonl(
            self.root / ".accept" / "usage.jsonl",
            {"ts": "2026-01-01T00:00:00Z", "model": "test-model", "tokens_input": 10, "tokens_output": 5, "cost": 0.01},
        )
        (self.root / ".accept").mkdir(parents=True, exist_ok=True)
        (self.root / ".accept" / "snapshot.json").write_text(
            json.dumps({"created_at": "2026-01-01T00:00:00Z", "dir": "/tmp/snap", "files": ["app.py"]}),
            encoding="utf-8",
        )
        self.assemble(sample_run())
        text = (self.root / "evidence" / "EVIDENCE.md").read_text(encoding="utf-8")
        self.assertIn("test-model", text)
        self.assertIn("/tmp/snap", text)

    def test_no_baseline_is_surfaced(self) -> None:
        (self.root / ".accept" / "manifest.baseline.json").unlink()
        payload = self.assemble(sample_run())
        self.assertFalse(payload["changes"]["baseline_available"])
        text = (self.root / "evidence" / "EVIDENCE.md").read_text(encoding="utf-8")
        self.assertIn("missing", text)


if __name__ == "__main__":
    unittest.main()
