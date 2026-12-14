"""End-to-end CLI test: the full loop, including the completion gate."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"

APP_BROKEN = "def add(a, b):\n    return a - b\n"
APP_FIXED = "def add(a, b):\n    return a + b\n"


def run_cli(args, cwd: Path) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "acceptance_loop", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
    )


class CliEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.ws = Path(tempfile.mkdtemp())
        (self.ws / "app.py").write_text(APP_BROKEN, encoding="utf-8")
        (self.ws / "check_app.py").write_text(
            "import app\nprint(app.add(1, 1))\n", encoding="utf-8"
        )
        self.criteria = [
            {
                "id": "C1",
                "title": "add(1, 1) returns 2",
                "kind": "command_output",
                "command": f'"{sys.executable}" -B check_app.py',
                "expect": r"^2$",
            },
            {
                "id": "C2",
                "title": "implementation adds",
                "kind": "file_content",
                "pattern": "app.py",
                "expect": r"return a \+ b",
            },
            {
                "id": "C3",
                "title": "change stays bounded",
                "kind": "scope_containment",
                "max_files": 5,
                "max_lines": 50,
            },
        ]

    def init_and_freeze(self) -> None:
        criteria_json = json.dumps(self.criteria)
        result = run_cli(
            [
                "init",
                "--task",
                "make add() return the sum",
                "--id",
                "E2E-1",
                "--criteria",
                criteria_json,
                "--unverified",
                "visual appearance, third-party service",
            ],
            self.ws,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        result = run_cli(["freeze", "--reason", "criteria agreed"], self.ws)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_full_loop_fails_then_passes(self) -> None:
        self.init_and_freeze()

        # The work is not done yet, so the gate must refuse.
        check = run_cli(["check"], self.ws)
        self.assertEqual(check.returncode, 1, check.stdout + check.stderr)
        done = run_cli(["done"], self.ws)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("not done", done.stderr)

        # Fix the work, then the gate must open.
        (self.ws / "app.py").write_text(APP_FIXED, encoding="utf-8")
        # Clear bytecode caches: app.py changed without changing its size, so a
        # stale .pyc could otherwise be loaded and the check would still see the
        # old implementation.
        shutil.rmtree(self.ws / "__pycache__", ignore_errors=True)
        check = run_cli(["check"], self.ws)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        done = run_cli(["done"], self.ws)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

        evidence = run_cli(["evidence"], self.ws)
        self.assertEqual(evidence.returncode, 0, evidence.stdout + evidence.stderr)
        pack = self.ws / "evidence" / "EVIDENCE.md"
        self.assertTrue(pack.exists())
        text = pack.read_text(encoding="utf-8")
        self.assertIn("**PASS**", text)
        self.assertIn("visual appearance", text)
        self.assertIn("app.py", text)
        self.assertTrue((self.ws / "evidence" / "evidence.json").exists())

    def test_check_refuses_unfrozen_contract(self) -> None:
        run_cli(
            [
                "init",
                "--task",
                "t",
                "--criteria",
                json.dumps([{"id": "C1", "kind": "command", "command": "exit 0"}]),
            ],
            self.ws,
        )
        result = run_cli(["check"], self.ws)
        self.assertEqual(result.returncode, 2)
        self.assertIn("not frozen", result.stderr)

    def test_checkpoint_creates_a_rollback_snapshot(self) -> None:
        self.init_and_freeze()
        result = run_cli(["checkpoint", "--note", "before edit"], self.ws)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        snapshot = Path(payload["snapshot"])
        self.assertTrue(snapshot.exists())
        self.assertTrue((snapshot / "app.py").exists())
        (self.ws / ".accept" / "snapshot.json").exists()

    def test_status_and_validate(self) -> None:
        self.init_and_freeze()
        result = run_cli(["validate"], self.ws)
        self.assertEqual(result.returncode, 0, result.stderr)
        status = run_cli(["status"], self.ws)
        # No check run has happened yet, so status must say so.
        self.assertEqual(status.returncode, 2)
        self.assertIn("no check run", status.stderr)

    def test_usage_records_are_kept(self) -> None:
        run_cli(
            [
                "usage",
                "--model",
                "test-model",
                "--tokens-input",
                "100",
                "--tokens-output",
                "50",
                "--cost",
                "0.02",
            ],
            self.ws,
        )
        log = self.ws / ".accept" / "usage.jsonl"
        self.assertTrue(log.exists())
        record = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
        self.assertEqual(record["model"], "test-model")
        self.assertEqual(record["cost"], 0.02)


if __name__ == "__main__":
    unittest.main()
