"""Contract loading, validation, hashing and the freeze/amend audit trail."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from acceptance_loop import contract as contract_mod


def minimal_contract() -> dict:
    return contract_mod.new_contract("do the thing", "T-1")


class NewContractTests(unittest.TestCase):
    def test_new_contract_is_valid_when_criteria_added(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [
            {"id": "C1", "kind": "command", "command": "exit 0"}
        ]
        self.assertEqual(contract_mod.validate(contract), [])

    def test_semantic_hash_ignores_metadata(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [{"id": "C1", "kind": "command", "command": "exit 0"}]
        before = contract_mod.semantic_hash(contract)
        contract_mod.freeze(contract, Path(tempfile.mkdtemp()) / "acceptance.json")
        self.assertEqual(before, contract_mod.semantic_hash(contract))


class ValidationTests(unittest.TestCase):
    def test_missing_required_fields(self) -> None:
        problems = contract_mod.validate({"schema_version": "1.0"})
        joined = " ".join(problems)
        self.assertIn("id is required", joined)
        self.assertIn("task is required", joined)
        self.assertIn("criteria must be a non-empty list", joined)

    def test_bad_schema_version(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [{"id": "C1", "kind": "command", "command": "exit 0"}]
        contract["schema_version"] = "2.0"
        self.assertTrue(any("schema_version" in p for p in contract_mod.validate(contract)))

    def test_unknown_kind_and_duplicate_ids(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [
            {"id": "C1", "kind": "vibes"},
            {"id": "C1", "kind": "command", "command": "exit 0"},
        ]
        problems = " ".join(contract_mod.validate(contract))
        self.assertIn("kind must be one of", problems)
        self.assertIn("is duplicated", problems)

    def test_command_expect_must_be_exit_form(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [
            {"id": "C1", "kind": "command", "command": "echo hi", "expect": "hello"}
        ]
        self.assertTrue(any("expect must look like" in p for p in contract_mod.validate(contract)))

    def test_command_output_requires_expect(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [{"id": "C1", "kind": "command_output", "command": "echo hi"}]
        self.assertTrue(any("expect" in p for p in contract_mod.validate(contract)))

    def test_file_criteria_require_pattern(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [{"id": "C1", "kind": "file_exists"}]
        self.assertTrue(any("pattern is required" in p for p in contract_mod.validate(contract)))

    def test_negative_scope_limits(self) -> None:
        contract = minimal_contract()
        contract["criteria"] = [{"id": "C1", "kind": "command", "command": "exit 0"}]
        contract["scope"]["max_files_changed"] = -1
        self.assertTrue(any("max_files_changed" in p for p in contract_mod.validate(contract)))


class FreezeAmendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "acceptance.json"
        contract = minimal_contract()
        contract["criteria"] = [{"id": "C1", "kind": "command", "command": "exit 0"}]
        contract_mod.save(contract, self.path)
        self.contract = contract_mod.load(self.path)

    def test_freeze_sets_flag_and_writes_audit(self) -> None:
        contract_mod.freeze(self.contract, self.path, reason="locked in")
        self.assertTrue(contract_mod.load(self.path)["frozen"])
        trail = contract_mod.audit_trail(self.path)
        self.assertEqual(trail[-1]["action"], "freeze")
        self.assertEqual(trail[-1]["reason"], "locked in")

    def test_amend_requires_reason_and_unfreezes(self) -> None:
        contract_mod.freeze(self.contract, self.path)
        contract_mod.amend(self.contract, self.path, reason="requirement changed", note="scope widened")
        reloaded = contract_mod.load(self.path)
        self.assertFalse(reloaded["frozen"])
        self.assertEqual(reloaded["amend_log"][-1]["reason"], "requirement changed")
        actions = [entry["action"] for entry in contract_mod.audit_trail(self.path)]
        self.assertEqual(actions, ["freeze", "amend"])

    def test_save_load_round_trip(self) -> None:
        contract_mod.save(self.contract, self.path)
        self.assertEqual(contract_mod.load(self.path), self.contract)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["id"], "T-1")


if __name__ == "__main__":
    unittest.main()
