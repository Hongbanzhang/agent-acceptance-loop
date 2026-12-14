"""Criteria evaluation: every kind, error handling and output redaction."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from acceptance_loop import manifest as manifest_mod
from acceptance_loop import verifier
from acceptance_loop.contract import new_contract, save


def make_workspace() -> Path:
    root = Path(tempfile.mkdtemp())
    (root / "app.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (root / "notes.md").write_text("# Notes\n\nstale content\n", encoding="utf-8")
    return root


def contract_with(criteria, contract_id: str = "T-1") -> dict:
    contract = new_contract("test task", contract_id)
    contract["criteria"] = criteria
    return contract


class CommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_workspace()
        self.contract_path = self.root / "acceptance.json"
        self.contract_path.write_text("{}", encoding="utf-8")

    def run_one(self, criterion: dict, timeout: int = 60) -> dict:
        run = verifier.run_criteria(
            contract_with([criterion]),
            self.root,
            contract_path=self.contract_path,
            out_dir=self.root / "out",
            timeout=timeout,
        )
        return run["criteria"][0]

    def test_command_pass_and_fail_on_exit_code(self) -> None:
        record = self.run_one({"id": "C1", "kind": "command", "command": "exit 0"})
        self.assertEqual(record["status"], verifier.PASS)
        record = self.run_one({"id": "C1", "kind": "command", "command": "exit 3", "expect": "exit 3"})
        self.assertEqual(record["status"], verifier.PASS)
        record = self.run_one({"id": "C1", "kind": "command", "command": "exit 4", "expect": "exit 0"})
        self.assertEqual(record["status"], verifier.FAIL)
        self.assertIn("exit code 4", record["detail"])

    def test_command_output_regex(self) -> None:
        record = self.run_one(
            {
                "id": "C1",
                "kind": "command_output",
                "command": "echo hello-acceptance",
                "expect": r"hello-acceptance",
            }
        )
        self.assertEqual(record["status"], verifier.PASS)
        record = self.run_one(
            {"id": "C1", "kind": "command_output", "command": "echo hello", "expect": r"^goodbye$"}
        )
        self.assertEqual(record["status"], verifier.FAIL)

    def test_timeout_is_an_error_not_a_pass(self) -> None:
        command = f'"{sys.executable}" -c "import time; time.sleep(5)"'
        record = self.run_one(
            {"id": "C1", "kind": "command", "command": command, "expect": "exit 0"}, timeout=1
        )
        self.assertEqual(record["status"], verifier.ERROR)
        self.assertIn("timed out", record["error"])

    def test_output_is_redacted(self) -> None:
        record = self.run_one(
            {
                "id": "C1",
                "kind": "command_output",
                "command": "echo api_key=sk-abcdefghijklmnop",
                "expect": "api_key",
            }
        )
        self.assertEqual(record["status"], verifier.PASS)
        self.assertNotIn("sk-abcdefghijklmnop", record["output_tail"])
        self.assertIn("***", record["output_tail"])

    def test_output_files_and_jsonl_are_written(self) -> None:
        self.run_one({"id": "C1", "kind": "command", "command": "echo captured"})
        out_dir = self.root / "out"
        self.assertTrue((out_dir / "checks.json").exists())
        self.assertTrue((out_dir / "checks.md").exists())
        self.assertTrue((out_dir / "checks.jsonl").exists())
        self.assertTrue((out_dir / "evidence" / "C1.txt").exists())

    def test_verdict_is_fail_when_any_blocking_criterion_fails(self) -> None:
        contract = contract_with(
            [
                {"id": "C1", "kind": "command", "command": "exit 0"},
                {"id": "C2", "kind": "command", "command": "exit 1"},
            ]
        )
        run = verifier.run_criteria(contract, self.root, contract_path=self.contract_path)
        self.assertEqual(run["verdict"], verifier.FAIL)
        self.assertEqual([f["id"] for f in run["blocking_failures"]], ["C2"])
        self.assertEqual(run["summary"]["passed"], 1)

    def test_non_blocking_failure_does_not_fail_the_verdict(self) -> None:
        contract = contract_with(
            [
                {"id": "C1", "kind": "command", "command": "exit 0"},
                {"id": "C2", "kind": "command", "command": "exit 1", "blocking": False},
            ]
        )
        run = verifier.run_criteria(contract, self.root, contract_path=self.contract_path)
        self.assertEqual(run["verdict"], verifier.PASS)


class FileCriteriaTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_workspace()
        self.contract_path = self.root / "acceptance.json"
        self.contract_path.write_text("{}", encoding="utf-8")

    def run_one(self, criterion: dict) -> dict:
        run = verifier.run_criteria(
            contract_with([criterion]), self.root, contract_path=self.contract_path
        )
        return run["criteria"][0]

    def test_file_exists_and_absent(self) -> None:
        self.assertEqual(self.run_one({"id": "C1", "kind": "file_exists", "pattern": "app.py"})["status"], verifier.PASS)
        self.assertEqual(self.run_one({"id": "C1", "kind": "file_exists", "pattern": "*.md"})["status"], verifier.PASS)
        self.assertEqual(self.run_one({"id": "C1", "kind": "file_absent", "pattern": "missing.py"})["status"], verifier.PASS)
        self.assertEqual(self.run_one({"id": "C1", "kind": "file_absent", "pattern": "app.py"})["status"], verifier.FAIL)

    def test_file_content_any_and_all(self) -> None:
        any_criterion = {
            "id": "C1",
            "kind": "file_content",
            "pattern": "*.py",
            "expect": "return a - b",
        }
        self.assertEqual(self.run_one(any_criterion)["status"], verifier.PASS)
        all_criterion = dict(any_criterion, id="C2", match="all", expect="def add")
        self.assertEqual(self.run_one(all_criterion)["status"], verifier.PASS)
        missing = dict(any_criterion, id="C3", expect="no-such-text-here")
        self.assertEqual(self.run_one(missing)["status"], verifier.FAIL)

    def test_file_content_without_matching_file_fails(self) -> None:
        record = self.run_one({"id": "C1", "kind": "file_content", "pattern": "nope*.py", "expect": "x"})
        self.assertEqual(record["status"], verifier.FAIL)
        self.assertIn("no file matched", record["detail"])


class ScopeContainmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_workspace()
        self.contract_path = self.root / "acceptance.json"
        contract = new_contract("scope test")
        contract["scope"]["max_files_changed"] = 10
        contract["scope"]["max_changed_lines"] = 50
        contract["criteria"] = [{"id": "C1", "kind": "scope_containment"}]
        save(contract, self.contract_path)
        manifest_mod.write_manifest(
            manifest_mod.baseline_path(self.contract_path),
            manifest_mod.scan(self.root, contract["scope"]),
        )

    def test_no_changes_passes(self) -> None:
        run = verifier.run_criteria(
            contract_with([{"id": "C1", "kind": "scope_containment"}]),
            self.root,
            contract_path=self.contract_path,
        )
        self.assertEqual(run["criteria"][0]["status"], verifier.PASS)

    def test_change_within_limits_passes(self) -> None:
        (self.root / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        run = verifier.run_criteria(
            contract_with([{"id": "C1", "kind": "scope_containment", "max_files": 10, "max_lines": 50}]),
            self.root,
            contract_path=self.contract_path,
        )
        self.assertEqual(run["criteria"][0]["status"], verifier.PASS)

    def test_too_many_files_fails(self) -> None:
        for index in range(3):
            (self.root / f"extra_{index}.py").write_text("x = 1\n", encoding="utf-8")
        run = verifier.run_criteria(
            contract_with([{"id": "C1", "kind": "scope_containment", "max_files": 1, "max_lines": 1000}]),
            self.root,
            contract_path=self.contract_path,
        )
        record = run["criteria"][0]
        self.assertEqual(record["status"], verifier.FAIL)
        self.assertIn("exceeds the limit", record["detail"])

    def test_missing_baseline_is_reported(self) -> None:
        missing = self.root / "no-contract-here" / "acceptance.json"
        missing.parent.mkdir(parents=True, exist_ok=True)
        missing.write_text("{}", encoding="utf-8")
        run = verifier.run_criteria(
            contract_with([{"id": "C1", "kind": "scope_containment"}]),
            self.root,
            contract_path=missing,
        )
        record = run["criteria"][0]
        self.assertEqual(record["status"], verifier.FAIL)
        self.assertIn("baseline", record["detail"])


if __name__ == "__main__":
    unittest.main()
