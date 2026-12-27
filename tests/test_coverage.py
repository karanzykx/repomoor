"""Folder coverage, what a changed file reaches, and rules whose patterns match nothing."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
from repomoor import coverage, inventory, loading
from repomoor.patterns import judge, split_patterns

FILES = [p.split("/") for p in ("README.md", "src/a.ts", "src/api/deep/b.ts", "docs/x/y.md", "lib/C.go")]


class PatternTests(unittest.TestCase):
    def test_only_documented_syntax_is_judged(self):
        cases = [
            ("claude", "*.md", True), ("claude", "/*.md", True), ("claude", "/*.ts", False), ("claude", "src/**/*.{ts,tsx}", True), ("claude", "src/**", True),
            ("claude", "src/**/*", True), ("claude", "src/api/*.ts", False), ("claude", "src/a.ts/**", False), ("claude", "**/deep/**", True), ("claude", "{src,lib}/{a,b}.{ts,js}", True),
            ("claude", "a[bc]/**", None), ("claude", "src/?.ts", None), ("claude", "!src/**", None), ("claude", "{a,{b,c}}", None), ("claude", "src/**.ts", None),
            ("cursor", "src/*.ts", True), ("cursor", "*.rs", False), ("cursor", "rust/", None), ("cursor", "src/*.{ts}", None),
            ("copilot", "**", True), ("copilot", "**/*.py", False), ("copilot", "../x/**", None),
        ]
        for vendor, pattern, expected in cases:
            with self.subTest(vendor=vendor, pattern=pattern):
                self.assertIs(judge(vendor, pattern, FILES, ["dist"]), expected)

    def test_a_pattern_is_dead_only_if_no_reading_matches(self):
        self.assertIs(judge("cursor", "*.ts", FILES, []), True)  # the docs say root only; many people mean everywhere
        self.assertIs(judge("copilot", "lib/c.go", FILES, []), None)  # matches where case does not matter
        for pattern in ("dist/**", "dist/x/*.js"):
            self.assertIs(judge("claude", pattern, FILES, ["dist"]), None)  # that folder was not listed

    def test_splitting(self):
        self.assertEqual(split_patterns('["**/*.py", "src/{a,b}/*"]'), ["**/*.py", "src/{a,b}/*"])
        self.assertEqual(split_patterns("a, 'b',,c"), ["a", "b", "c"])

    def test_hostile_patterns_stay_fast(self):
        begin = time.monotonic()
        judge("claude", "*a" * 140 + "b", [["a" * 250]] * 5000, [])
        judge("claude", "**/a/" * 55 + "b", [["a"] * 60] * 1000, [])
        judge("claude", "{a,b}" * 50, FILES, [])
        self.assertLess(time.monotonic() - begin, 10)


class Project(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.top = Path(self._tmp.name).resolve()

    def write(self, name: str, files: dict[str, str]) -> loading.Files:
        root = self.top / name
        root.mkdir(exist_ok=True)
        for rel, body in files.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(body.encode("utf-8"))
        return loading.Files(root, inventory.take_inventory(root))

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(BASE / "repomoor.py"), *args], cwd=self.top, capture_output=True, text=True, encoding="utf-8",
                              timeout=30, env={**os.environ, "PYTHONIOENCODING": "utf-8"})


class RuleTests(Project):
    RULE = "---\npaths: old/**\n---\nr\n"

    def finding(self, files, *args) -> list[str]:
        self.write("p", files)
        return [f["code"] for f in json.loads(self.run_cli("p", "--json", "--agents", "claude", *args).stdout)["findings"]]

    def test_a_rule_for_a_folder_that_is_gone(self):
        self.assertEqual(self.finding({".claude/rules/r.md": self.RULE, "src/a.ts": ""}), ["rule-matches-nothing"])
        self.assertEqual(self.finding({"old/a.ts": ""}), [])

    def test_one_live_or_unclear_pattern_is_enough_to_stay_quiet(self):
        for paths in ("old/**, src/**", "old/**, a[b]/**"):
            with self.subTest(paths=paths):
                self.assertEqual(self.finding({".claude/rules/r.md": f"---\npaths: {paths}\n---\nr\n", "src/a.ts": ""}), [])

    def test_nested_rules_use_their_own_folder(self):
        self.assertEqual(self.finding({"web/.claude/rules/r.md": "---\npaths: src/**\n---\nr\n", "web/src/a.ts": ""}, "--from", "web"), [])
        self.assertEqual(self.finding({"web/.claude/rules/r.md": "---\npaths: web/src/**\n---\nr\n"}, "--from", "web"), ["rule-matches-nothing"])

    def test_ignored_folders_are_not_judged(self):
        self.assertEqual(self.finding({".claude/rules/r.md": self.RULE, ".gitignore": "old/\n", "old/a.ts": "", "k": ""}), [])


class ScopeTests(Project):
    def test_which_folders_count(self):
        files = self.write("p", {"AGENTS.md": "a\n", "db/AGENTS.md": "d\n", "web/.claude/rules/r.md": "r\n", ".claude/skills/x/AGENTS.md": "s\n", "src/a.ts": "", "api/k": ""})
        contracts = [{"scope": "api"}, {"scope": "."}, {"id": "file"}]
        self.assertEqual(coverage.scopes(files, contracts), (["", "api", "db", "web"], 0))

    def test_the_number_is_bounded_but_contracts_are_kept(self):
        files = self.write("p", {f"p{i:03}/AGENTS.md": "x\n" for i in range(90)})
        folders, left_out = coverage.scopes(files, [{"scope": "zz"}])
        self.assertEqual((len(folders), folders[:2], left_out), (coverage.MAX_SCOPES, ["", "zz"], 92 - coverage.MAX_SCOPES))

    def test_rows_and_report(self):
        contract = {"id": "db", "kind": "instruction_loaded", "agents": ["claude", "codex"], "scope": "db", "path": "db/AGENTS.md", "required_state": "always"}
        self.write("p", {"AGENTS.md": "a\n", "CLAUDE.md": "@AGENTS.md\n", "db/AGENTS.md": "d\n", ".repomoor/contracts.json": json.dumps({"schema_version": 1, "contracts": [contract]})})
        result = json.loads(self.run_cli("coverage", "p", "--json").stdout)
        rows = {(r["scope"], r["agent"]): r for r in result["rows"]}
        self.assertEqual({a: rows["db", a]["result"] for a in loading.NAMES}, {"claude": "fail", "codex": "pass", "copilot": "no-contract", "cursor": "no-contract", "gemini": "no-contract"})
        self.assertEqual(rows["db", "claude"]["own_instructions"], {"db/AGENTS.md": "not_loaded"})
        self.assertEqual((rows[".", "gemini"]["startup"], rows[".", "codex"]["complete"]), ([], True))
        text = self.run_cli("coverage", "p").stdout
        for expected in ("FAIL", "none", "db/AGENTS.md: claude, gemini", "No agent was run"):
            self.assertIn(expected, text)

    def test_one_walk_and_unusable_contracts(self):
        self.write("p", {"AGENTS.md": "a\n", ".repomoor/contracts.json": "{"})
        self.assertEqual(self.run_cli("coverage", "p").returncode, 2)


class ReachTests(Project):
    def reach(self, before, after, *args):
        self.write("a", before), self.write("b", after)
        return {r["path"]: r for r in json.loads(self.run_cli("compare", "a", "b", "--json", *args).stdout)["reach"]}

    def test_a_changed_file_lists_agents_and_folders(self):
        base = {"AGENTS.md": "a\n", "db/AGENTS.md": "d\n", "docs/style.md": "s\n", "db/CLAUDE.md": "@../docs/style.md\n"}
        found = self.reach(base, {**base, "AGENTS.md": "a2\n", "docs/style.md": "s2\n"})
        self.assertEqual({p: r["change"] for p, r in found.items()}, {"AGENTS.md": "edited", "docs/style.md": "edited"})
        self.assertEqual({e["agent"]: e["scopes"] for e in found["AGENTS.md"]["loaded_by"]}, {"claude": ["."], "codex": [".", "db"], "copilot": [".", "db"], "cursor": [".", "db"]})
        self.assertEqual({e["agent"] for e in found["docs/style.md"]["loaded_by"]}, {"claude", "copilot"})

    def test_settings_and_contracts(self):
        contract = {"id": "shared", "kind": "instruction_loaded", "agents": ["claude"], "path": "AGENTS.md", "required_state": "always"}
        base = {"AGENTS.md": "a\n", "TEAM.md": "t\n", "svc/TEAM.md": "t\n", ".codex/config.toml": "x = 1\n",
                ".repomoor/contracts.json": json.dumps({"schema_version": 1, "contracts": [contract, {**contract, "id": "svc", "scope": "svc"}]})}
        found = self.reach(base, {**base, ".codex/config.toml": 'project_doc_fallback_filenames = ["TEAM.md"]\n', "CLAUDE.md": "c\n"})
        self.assertEqual(found[".codex/config.toml"]["loaded_by"][0]["scopes"], ["svc"])
        self.assertEqual(found["CLAUDE.md"]["broke_contracts"], ["shared", "svc"])

    def test_code_changes_reach_nothing(self):
        self.assertEqual(self.reach({"AGENTS.md": "a\n", "x.py": "1\n"}, {"AGENTS.md": "a\n", "x.py": "2\n"}), {})


if __name__ == "__main__":
    unittest.main()
