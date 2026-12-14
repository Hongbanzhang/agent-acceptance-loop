"""Run the whole acceptance loop against a task that fails first.

Usage, from the repo root:

    python examples/demo.py

The demo builds a throwaway workspace, shows the completion gate refusing a
not-yet-correct implementation, fixes it, and prints the generated EVIDENCE.md.
Nothing outside a temporary directory is touched.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"

APP_BROKEN = "def add(a, b):\n    return a - b\n"
APP_FIXED = "def add(a, b):\n    return a + b\n"

CRITERIA = [
    {
        "id": "C1",
        "title": "add(1, 1) returns 2",
        "kind": "command_output",
        "command": f'"{sys.executable}" -B check_app.py',
        "expect": r"^2$",
    },
    {
        "id": "C2",
        "title": "implementation actually adds",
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


def run(args, cwd: Path) -> int:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-m", "acceptance_loop", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        env=env,
    )
    output = (result.stdout or "") + (result.stderr or "")
    if output.strip():
        print(output.rstrip())
    print(f"  -> exit {result.returncode}\n")
    return result.returncode


def main() -> int:
    workspace = Path(tempfile.mkdtemp(prefix="acceptance-demo-"))
    (workspace / "app.py").write_text(APP_BROKEN, encoding="utf-8")
    (workspace / "check_app.py").write_text(
        "import app\nprint(app.add(1, 1))\n", encoding="utf-8"
    )

    print(f"workspace: {workspace}\n")

    print("1. init — capture the baseline and write the contract")
    run(
        [
            "init",
            "--task",
            "make add() return the sum of its arguments",
            "--id",
            "DEMO-1",
            "--criteria",
            json.dumps(CRITERIA),
            "--unverified",
            "visual appearance",
        ],
        workspace,
    )

    print("2. freeze — lock the definition of done")
    run(["freeze", "--reason", "demo criteria agreed"], workspace)

    print("3. checkpoint — take a rollback anchor before changing anything")
    run(["checkpoint", "--note", "pre-fix snapshot"], workspace)

    print("4. check — the implementation is wrong, so this must fail")
    run(["check"], workspace)

    print("5. done — the gate must refuse while the check did not pass")
    run(["done"], workspace)

    print("6. fix the work, then check again")
    (workspace / "app.py").write_text(APP_FIXED, encoding="utf-8")
    run(["check"], workspace)

    print("7. done — now the gate opens")
    run(["done"], workspace)

    print("8. evidence — emit the reviewable pack")
    run(["evidence"], workspace)

    pack = workspace / "evidence" / "EVIDENCE.md"
    print("\n" + "=" * 72)
    print("EVIDENCE.md")
    print("=" * 72)
    print(pack.read_text(encoding="utf-8"))
    print(f"\nEvidence pack: {pack}")
    print(f"Machine-readable: {workspace / 'evidence' / 'evidence.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
