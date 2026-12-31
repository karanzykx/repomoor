"""Instruction contracts: strict validation, honest results, and a policy a change cannot switch off."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
from repomoor import cli, contracts, inventory, loading
from repomoor.checks import completeness

LOADED = {"id": "shared", "kind": "instruction_loaded", "agents": ["claude"], "path": "AGENTS.md", "required_state": "always"}
EXISTS = {"id": "security", "kind": "file_exists", "path": "docs/security.md"}
BUDGET = {"id": "budget", "kind": "max_startup_tokens", "agents": ["claude"], "maximum": 100, "severity": "warning"}
FILE = contracts.DEFAULT_PATH


def policy(*items) -> str:
    return json.dumps({"schema_version": 1, "contracts": list(items)})


class ContractCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.top = Path(self._tmp.name).resolve()
        self.root = self.top / "after"
        self.root.mkdir()

    def write(self, files: dict[str, str], root: Path | None = None) -> None:
        for rel, body in files.items():
            path = (root or self.root) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body.encode("utf-8"))

    def evaluate(self, files: dict[str, str], *items, agents=None, **changes) -> list[dict]:
        self.write(files)
        inv = {**inventory.take_inventory(self.root), **changes}
        return contracts.evaluate(contracts.validate(json.loads(policy(*items))), loading.Files(self.root, inv), inv, agents or list(loading.NAMES))

    def outcome(self, files, *items, **options):
        return [(r["status"], r["reason_code"]) for r in self.evaluate(files, *items, **options)]

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(BASE / "repomoor.py"), *args], cwd=self.top, capture_output=True, text=True, encoding="utf-8",
                              timeout=30, stdin=subprocess.DEVNULL, env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def compare(self, before: dict[str, str], after: dict[str, str], *args: str) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory(dir=self.top) as d:
            for name, files in (("a", before), ("b", after)):
                (Path(d) / name).mkdir()
                self.write(files, Path(d) / name)
            out = self.run_cli("compare", f"{d}/a", f"{d}/b", "--json", "--strict", *args)
            self.assertEqual(out.stderr, "")
            return out.returncode, json.loads(out.stdout)

    def rows(self, result):
        return [(r["result"]["contract_id"], r["result"]["agent"], r["change"]) for r in result["contracts"]["results"]]


class ValidationTests(ContractCase):
    def problems(self, data) -> str:
        with self.assertRaises(contracts.ContractError) as caught:
            contracts.validate(data)
        return "; ".join(caught.exception.problems)

    def test_each_mistake_is_named(self):
        def one(**change):
            item = {**LOADED, **change}
            return {"schema_version": 1, "contracts": [{k: v for k, v in item.items() if v is not None}]}
        cases = [
            ([], "one JSON object"), ({"contracts": []}, "schema_version"), ({"schema_version": 2, "contracts": []}, "schema_version"),
            ({"schema_version": True, "contracts": []}, "schema_version"), ({"schema_version": 1}, "must be a list"),
            ({"schema_version": 1, "contracts": [], "contract": []}, "unknown field 'contract'"), ({"schema_version": 1, "contracts": ["x"]}, "must be an object"),
            ({"schema_version": 1, "contracts": [LOADED, LOADED]}, "used twice"), (one(kind="run_command"), "kind must be"), (one(kind=["x"]), "kind must be"),
            (one(id="Bad Id"), "id must be"), (one(id=None), "id must be"), (one(agents=["cluade"]), "unknown agent 'cluade'"), (one(agents=[]), "list of agent names"),
            (one(agents="claude"), "list of agent names"), (one(agents=["claude", "claude"]), "twice"), (one(required_state="loaded"), "required_state"),
            (one(required_state="absent"), "required_state"), (one(required_state=None), "required_state is missing"), (one(severity="fatal"), "severity"),
            (one(sevrity="error"), "unknown field 'sevrity'"), (one(command="rm -rf /"), "unknown field 'command'"),
        ]
        cases += [(one(path=p), "path must be") for p in ("/etc/passwd", "../x.md", "a/../../x", "C:/x", "a\\b", "", "./a", "a//b", "a\0b", 7)]
        cases += [(one(scope=s), "scope must be") for s in ("/", "..", "a/..", "", None if False else 3)]
        cases += [({"schema_version": 1, "contracts": [{**BUDGET, "maximum": m}]}, "maximum must be") for m in (-1, 0, 1.5, "5", True, 10**9)]
        for data, expected in cases:
            with self.subTest(expected=expected, data=str(data)[:90]):
                self.assertIn(expected, self.problems(data))
        self.assertIn("at most", self.problems({"schema_version": 1, "contracts": [{**EXISTS, "id": f"c{i}"} for i in range(201)]}))

    def test_files_that_cannot_be_trusted_are_errors_never_an_empty_policy(self):
        cases = {"broken": "{nope", "deep": "[" * 500, "large": policy(EXISTS) + " " * 70_000, "repeated key": '{"schema_version": 1, "contracts": [], "contracts": []}',
                 "not text": "\x00\x01", "empty": ""}
        for name, text in cases.items():
            with self.subTest(case=name):
                self.write({FILE: text})
                out = self.run_cli("verify", "after")
                self.assertEqual((out.returncode, out.stdout), (2, ""))
                self.assertIn("nothing was verified", out.stderr)

    def test_the_contract_file_may_not_be_a_link_or_leave_the_project(self):
        self.write({"x.json": policy(EXISTS)}, self.top)
        for rel in ("../x.json", str(self.top / "x.json"), "missing.json"):
            self.assertEqual(self.run_cli("verify", "after", "--contracts", rel).returncode, 2, rel)
        (self.root / ".repomoor").mkdir()
        try:
            (self.root / FILE).symlink_to(self.top / "x.json")
        except OSError:
            self.skipTest("symlinks unavailable")
        self.assertEqual(self.run_cli("verify", "after").returncode, 2)

    def test_control_characters_in_a_bad_file_do_not_reach_the_terminal(self):
        self.write({FILE: policy({**LOADED, "\x1b[31mevil": 1})})
        self.assertNotIn("\x1b", self.run_cli("verify", "after").stderr)


class EvaluationTests(ContractCase):
    def test_instruction_states(self):
        rule = {**LOADED, "path": ".claude/rules/r.md"}
        scoped = "---\npaths: src/**\n---\nr\n"
        self.assertEqual(self.outcome({".claude/rules/r.md": scoped}, {**rule, "required_state": "conditional"}), [("fail", "matches-no-file")])
        self.write({"src/a.ts": ""})
        self.assertEqual(self.outcome({"AGENTS.md": "a\n"}, LOADED), [("pass", "loaded")])
        self.assertEqual(self.outcome({".claude/rules/r.md": scoped}, rule), [("fail", "only-when-relevant")])
        self.assertEqual(self.outcome({}, {**rule, "required_state": "conditional"}), [("pass", "loaded")])
        self.assertEqual(self.outcome({}, {**LOADED, "required_state": "conditional"}), [("pass", "loaded")])
        self.assertEqual(self.outcome({"CLAUDE.md": "c\n"}, LOADED), [("fail", "not-loaded")])
        self.assertEqual(self.outcome({"CLAUDE.md": "c\n@AGENTS.md\n"}, LOADED), [("pass", "loaded")])
        (self.root / "AGENTS.md").unlink()
        self.assertEqual(self.outcome({}, LOADED), [("fail", "file-missing")])

    def test_a_failure_names_its_evidence_and_the_file_behind_it(self):
        result, = self.evaluate({"AGENTS.md": "a\n", "CLAUDE.md": "c\n"}, LOADED)
        self.assertEqual((result["evidence_level"], result["expected"], result["actual"], result["affected_paths"]),
                         ("predicted", {"state": "always"}, {"state": "not_loaded"}, ["AGENTS.md", "CLAUDE.md"]))

    def test_scopes(self):
        item = {**LOADED, "agents": ["codex"], "scope": "packages/db", "path": "packages/db/AGENTS.md"}
        files = {"packages/db/AGENTS.md": "d\n"}
        self.assertEqual(self.outcome(files, item), [("pass", "loaded")])
        self.assertEqual(self.outcome({}, {**item, "scope": "."}), [("fail", "not-loaded")])
        self.assertEqual(self.outcome({}, {**item, "scope": "packages/gone"}), [("fail", "scope-missing")])
        self.assertEqual(self.outcome({"packages/db/AGENTS.override.md": "o\n"}, item), [("fail", "not-loaded")])

    def test_a_scope_that_is_not_scanned_is_unknown(self):
        item = {**LOADED, "scope": "packages/db", "path": "packages/db/AGENTS.md"}
        files = {"packages/db/AGENTS.md": "d\n"}
        self.assertEqual(self.outcome({**files, ".gitignore": "packages/\n"}, item), [("unknown", "not-settled")])

    def test_files_and_exact_names(self):
        self.assertEqual(self.outcome({"docs/security.md": "s\n"}, EXISTS), [("pass", "file-present")])
        self.assertEqual(self.outcome({}, {**EXISTS, "path": "docs/Security.md"}, {**EXISTS, "id": "b", "path": "docs"}), [("fail", "file-missing")] * 2)
        self.assertEqual(self.evaluate({}, EXISTS)[0]["evidence_level"], "observed")

    def test_links(self):
        self.write({"real.md": "x\n"})
        self.write({"secret.md": "x\n"}, self.top)
        try:
            (self.root / "inside.md").symlink_to("real.md")
            (self.root / "outside.md").symlink_to(self.top / "secret.md")
            (self.root / "broken.md").symlink_to("nothing.md")
        except OSError:
            self.skipTest("symlinks unavailable")
        items = [{**EXISTS, "id": p, "path": p + ".md"} for p in ("inside", "outside", "broken")]
        self.assertEqual([r["status"] for r in self.evaluate({}, *items)], ["pass", "unknown", "fail"])

    def test_budget(self):
        self.assertEqual(self.outcome({"AGENTS.md": "x" * 400}, BUDGET), [("pass", "within-budget")])
        self.assertEqual(self.outcome({"AGENTS.md": "x" * 404}, BUDGET), [("fail", "over-budget")])

    def test_a_budget_is_about_the_start_only(self):
        """It is not certain that Copilot skips this rule, but it never loads at the start."""
        rule = {"AGENTS.md": "a\n", "a.ts": "", ".github/instructions/r.instructions.md": "---\napplyTo: '**'\nexcludeAgent: coding-agent\n---\nx\n"}
        item = {**LOADED, "agents": ["copilot"], "path": ".github/instructions/r.instructions.md"}
        self.assertEqual(self.outcome(rule, {**BUDGET, "agents": ["copilot"]}, item), [("pass", "within-budget"), ("unknown", "not-settled")])

    def test_an_end_cut_off_by_codex_is_a_failure(self):
        item = {**LOADED, "agents": ["codex"]}
        self.assertEqual(self.outcome({"AGENTS.md": "x" * (32 * 1024 + 1)}, item), [("fail", "cut-off")])

    def test_unknown_is_never_a_pass(self):
        self.write({"AGENTS.md": "a\n"})
        cut = {"truncated": True}
        self.assertEqual(self.outcome({}, BUDGET, {**LOADED, "id": "m", "path": "docs/x.md"}, **cut), [("unknown", "not-settled")] * 2)
        self.assertEqual(self.outcome({"AGENTS.md": "x" * 500}, BUDGET, **cut), [("fail", "over-budget")])  # more could only add
        self.assertEqual(self.outcome({"AGENTS.md": "x" * 200_000}, LOADED), [("unknown", "not-settled")])

    def test_a_nested_folder_that_was_not_fully_listed_cannot_pass(self):
        """Its own CLAUDE.md may be among the names that were never read."""
        item = {**LOADED, "scope": "db"}
        self.write({"AGENTS.md": "a\n", "db/k": ""})
        inv = inventory.take_inventory(self.root)
        self.assertEqual(self.outcome({}, item), [("pass", "loaded")])
        self.assertEqual(self.outcome({}, item, truncated=True, listed=inv["listed"] - {"db"}), [("unknown", "not-settled")])

    def test_one_walk_serves_every_contract_and_agent(self):
        self.write({"AGENTS.md": "a\n", "docs/security.md": "s\n", FILE: policy(EXISTS, *({**LOADED, "id": f"c{i}", "agents": list(loading.NAMES)} for i in range(50)))})
        with mock.patch.object(cli, "take_inventory", wraps=inventory.take_inventory) as walk, mock.patch("builtins.print"):
            self.assertEqual(cli.main(["verify", str(self.root), "--strict"]), 1)  # Gemini does not read AGENTS.md
        self.assertEqual(walk.call_count, 1)


class VerifyCommandTests(ContractCase):
    def test_exit_statuses(self):
        self.write({"AGENTS.md": "a\n"})
        cases = [(None, 0, 4), (policy(), 0, 4), (policy(LOADED), 0, 0), (policy(EXISTS), 0, 1), (policy({**LOADED, "scope": "node_modules/x"}), 0, 3), ("{", 2, 2)]
        self.write({"node_modules/x/k": ""})
        for text, plain, strict in cases:
            with self.subTest(text=text):
                if text is not None:
                    self.write({FILE: text})
                self.assertEqual((self.run_cli("verify", "after").returncode, self.run_cli("verify", "after", "--strict").returncode), (plain, strict))

    def test_nothing_to_verify_is_said_plainly(self):
        self.assertIn("Nothing was verified", self.run_cli("verify", "after").stdout)
        self.write({"AGENTS.md": "a\n", FILE: policy(LOADED)})
        out = self.run_cli("verify", "after", "--agents", "codex", "--strict")
        self.assertEqual(out.returncode, 4)
        self.assertNotIn("holds", out.stdout)

    def test_agents_filter_says_what_it_left_out(self):
        self.write({"AGENTS.md": "a\n", FILE: policy({**LOADED, "agents": ["claude", "codex", "gemini"]})})
        out = json.loads(self.run_cli("verify", "after", "--agents", "claude,codex", "--json").stdout)
        self.assertEqual((out["status"], out["counts"]["pass"], out["skipped"]), ("pass", 2, 1))

    def test_it_writes_nothing_and_ordinary_checks_do_not_need_contracts(self):
        self.write({"AGENTS.md": "a\n", FILE: policy(LOADED)})
        before = sorted(str(p) for p in self.root.rglob("*"))
        self.run_cli("verify", "after")
        self.assertEqual(sorted(str(p) for p in self.root.rglob("*")), before)
        self.write({FILE: "{broken"})
        self.assertEqual(self.run_cli("after").returncode, 0)

    def test_other_contract_file(self):
        self.write({"AGENTS.md": "a\n", "team/rules.json": policy(LOADED)})
        self.assertEqual(self.run_cli("verify", "after", "--strict", "--contracts", "team/rules.json").returncode, 0)


class PolicyTests(ContractCase):
    GOOD = {"AGENTS.md": "a\n", "docs/security.md": "s\n", FILE: policy(LOADED, EXISTS, BUDGET)}

    def test_every_change_of_state(self):
        broken = {**self.GOOD, "CLAUDE.md": "c\n"}
        self.assertEqual(self.rows(self.compare(self.GOOD, self.GOOD)[1]), [("shared", "claude", "stable"), ("security", "", "stable"), ("budget", "claude", "stable")])
        for one, two, change, code in ((self.GOOD, broken, "regression", 1), (broken, self.GOOD, "resolved", 0), (broken, broken, "existing-failure", 0)):
            with self.subTest(change=change):
                status, result = self.compare(one, two)
                self.assertEqual((self.rows(result)[0], status), (("shared", "claude", change), code))

    def test_known_to_unknown_is_incomplete_not_success(self):
        status, result = self.compare(self.GOOD, {**self.GOOD, "AGENTS.md": "x" * 200_000, "docs/security.md": "s\n"})
        self.assertIn(("shared", "claude", "incomplete"), self.rows(result))
        limited = policy({**LOADED, "scope": "svc"})
        files = {"AGENTS.md": "a\n", "svc/k": "", FILE: limited}
        status, result = self.compare(files, {**files, ".gitignore": "svc/\n"})
        self.assertEqual((status, result["status"], self.rows(result)), (3, "incomplete", [("shared", "claude", "incomplete")]))

    def test_deleting_a_required_file_fails_its_contract(self):
        after = {k: v for k, v in self.GOOD.items() if k not in ("AGENTS.md", "docs/security.md")}
        status, result = self.compare(self.GOOD, after)
        self.assertEqual((status, self.rows(result)[:2]), (1, [("shared", "claude", "regression"), ("security", "", "regression")]))

    def test_a_change_cannot_remove_or_soften_the_contract_it_breaks(self):
        broken = {**self.GOOD, "CLAUDE.md": "c" * 900}
        attempts = {
            "file deleted": {k: v for k, v in broken.items() if k != FILE},
            "contract deleted": {**broken, FILE: policy(EXISTS)},
            "list emptied": {**broken, FILE: policy()},
            "state softened": {**broken, FILE: policy({**LOADED, "path": "CLAUDE.md"}, EXISTS, BUDGET)},
            "agent dropped": {**broken, FILE: policy({**LOADED, "agents": ["codex"]}, EXISTS, BUDGET)},
            "budget raised": {**broken, FILE: policy(LOADED, EXISTS, {**BUDGET, "maximum": 9000})},
            "file broken": {**broken, FILE: "{"},
        }
        for name, after in attempts.items():
            with self.subTest(attempt=name):
                status, result = self.compare(self.GOOD, after)
                self.assertEqual(status, 1)
                self.assertIn(("shared", "claude", "regression"), self.rows(result))
                if name != "file broken":
                    self.assertTrue(any(p["weaker"] for p in result["contracts"]["policy_changes"]))
                else:
                    self.assertEqual((result["contracts"]["policy_changes"], result["contracts"]["problems"][0]["side"]), ([], "after"))

    def test_removing_a_contract_that_still_holds_is_shown_but_allowed(self):
        status, result = self.compare(self.GOOD, {**self.GOOD, FILE: policy(EXISTS, BUDGET)})
        self.assertEqual((status, result["contracts"]["policy_changes"]), (0, [{"contract_id": "shared", "change": "removed", "weaker": True, "fields": []}]))

    def test_new_and_stricter_contracts_that_fail_are_surfaced(self):
        base = {"AGENTS.md": "x" * 200, "CLAUDE.md": "@AGENTS.md\n"}
        status, result = self.compare(base, {**base, FILE: policy({**LOADED, "agents": ["claude", "gemini"]})})
        self.assertEqual((status, self.rows(result)), (1, [("shared", "claude", "new-passing"), ("shared", "gemini", "new-failing")]))
        old = {**base, FILE: policy(BUDGET)}
        status, result = self.compare(old, {**old, FILE: policy({**BUDGET, "maximum": 10})})
        self.assertEqual((status, self.rows(result)), (1, [("budget", "claude", "stable"), ("budget", "claude", "new-failing")]))
        self.assertFalse(result["contracts"]["policy_changes"][0]["weaker"])

    def test_a_budget_already_exceeded_can_get_worse(self):
        def files(n):
            return {"AGENTS.md": "x" * n, FILE: policy(BUDGET)}
        self.assertEqual(self.rows(self.compare(files(4000), files(4100))[1]), [("budget", "claude", "existing-failure")])
        status, result = self.compare(files(4000), files(8000))
        self.assertEqual((status, self.rows(result)), (1, [("budget", "claude", "worsened")]))

    def test_an_unusable_file_before_the_change_is_incomplete(self):
        status, result = self.compare({**self.GOOD, FILE: "{"}, self.GOOD)
        self.assertEqual((status, result["contracts"]["status"], {r[2] for r in self.rows(result)}), (3, "incomplete", {"new-passing"}))

    def test_checking_no_contract_is_not_reported_as_holding(self):
        with tempfile.TemporaryDirectory(dir=self.top) as d:
            for name in "ab":
                self.write({"AGENTS.md": "a\n", FILE: policy(LOADED)}, Path(d) / name)
            out = self.run_cli("compare", f"{d}/a", f"{d}/b", "--agents", "codex")
            self.assertIn("None of the contracts was checked", out.stdout)
            self.assertEqual(json.loads(self.run_cli("compare", f"{d}/a", f"{d}/b", "--agents", "codex", "--json").stdout)["contracts"]["status"], "none")

    def test_projects_without_contracts_are_unaffected(self):
        status, result = self.compare({"AGENTS.md": "a\n"}, {"AGENTS.md": "b\n"})
        self.assertEqual((status, result["contracts"]), (0, None))


class DemoTests(unittest.TestCase):
    def test_the_example_ends_as_described(self):
        out = subprocess.run([sys.executable, str(BASE / "examples" / "context_regression.py")], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)

    def test_reason_codes_are_documented(self):
        page = (BASE / "docs" / "CONTRACTS.md").read_text(encoding="utf-8")
        for name in (*contracts.REASONS, *contracts.KINDS, *contracts.CHANGES):
            self.assertIn(f"`{name}`", page)


if __name__ == "__main__":
    unittest.main()
