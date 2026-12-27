#!/usr/bin/env python3
"""A pull request that passes its tests but breaks what the coding agents are told.

Run it from a clone:  python3 examples/context_regression.py
It builds a small monorepo in a temporary folder, applies a harmless-looking change, shows what RepoMoor
reports, repairs the change and checks again. All output comes from the real command.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPOMOOR = Path(__file__).resolve().parents[1] / "repomoor.py"

CONTRACTS = {
    "schema_version": 1,
    "contracts": [
        {"id": "shared-engineering-rules", "kind": "instruction_loaded", "agents": ["claude", "codex"], "path": "AGENTS.md", "required_state": "always"},
        {"id": "database-guidance", "kind": "instruction_loaded", "agents": ["codex"], "scope": "packages/db",
         "path": "packages/db/AGENTS.md", "required_state": "always"},
        {"id": "security-guidelines", "kind": "file_exists", "path": "docs/security-guidelines.md"},
        {"id": "claude-context-budget", "kind": "max_startup_tokens", "agents": ["claude"], "maximum": 1500, "severity": "warning"},
    ],
}
BEFORE = {
    ".repomoor/contracts.json": json.dumps(CONTRACTS, indent=2) + "\n",
    "AGENTS.md": "# Engineering rules\n\n- Every API endpoint uses the shared auth middleware.\n- Read `docs/security-guidelines.md` before touching sessions.\n",
    "docs/security-guidelines.md": "# Security guidelines\n\nNever log session tokens.\n",
    "docs/handbook.md": "# Team handbook\n\n" + "How we plan, meet, review and write to each other, in more detail than any task needs.\n" * 90,
    "packages/db/AGENTS.md": "# Database\n\n- Every schema change ships with a migration in `packages/db/migrations/`.\n",
    "packages/db/migrations/0001_init.sql": "create table users (id integer primary key);\n",
    "packages/db/test_schema.py": "import pathlib, unittest\n\n\nclass SchemaTest(unittest.TestCase):\n    def test_first_migration(self):\n"
                                  "        self.assertIn('users', (pathlib.Path(__file__).parent / 'migrations/0001_init.sql').read_text())\n",
}
# Two people, two reasonable-looking additions.
CHANGE = {
    "CLAUDE.md": "# Claude\n\nPrefer small commits.\n\n@docs/handbook.md\n",
    "packages/db/AGENTS.override.md": "# This week\n\n- The reporting tables are frozen until Friday.\n",
}
REPAIR = {
    "CLAUDE.md": "@AGENTS.md\n\nPrefer small commits. The team handbook is in `docs/handbook.md`.\n",
    "packages/db/CLAUDE.md": "@AGENTS.md\n",
    "packages/db/AGENTS.md": BEFORE["packages/db/AGENTS.md"] + "- The reporting tables are frozen until Friday.\n",
}


def write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(text.encode("utf-8"))


def show(title: str, folder: Path, *command: str) -> int:
    print(f"\n=== {title}", flush=True)
    print("$ " + " ".join(command), flush=True)
    real = [sys.executable, "-B", str(REPOMOOR), *command[1:]] if command[0] == "repomoor" else [sys.executable, "-B", *command[1:]]
    status = subprocess.run(real, cwd=folder, stderr=subprocess.STDOUT).returncode
    print(f"[exit status {status}]", flush=True)
    return status


def main() -> int:
    with tempfile.TemporaryDirectory() as temp:
        top = Path(temp)
        write(top / "before", BEFORE)
        shutil.copytree(top / "before", top / "after")
        write(top / "after", CHANGE)
        tests = ("python3", "-m", "unittest", "discover", "-s", "after/packages/db")
        steps = [
            show("1. The project before the change keeps its contracts", top, "repomoor", "verify", "before", "--strict") == 0,
            show("2. After the change, the project's own tests still pass", top, *tests) == 0,
            show("3. RepoMoor compares the two versions", top, "repomoor", "compare", "before", "after", "--strict") == 1,
        ]
        (top / "after/packages/db/AGENTS.override.md").unlink()
        write(top / "after", REPAIR)
        steps.append(show("4. The change, repaired", top, "repomoor", "compare", "before", "after", "--strict") == 0)
    print("\nEvery step ended as described." if all(steps) else "\nA step did not end as described.")
    return 0 if all(steps) else 1


if __name__ == "__main__":
    raise SystemExit(main())
