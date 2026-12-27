"""The comparison engine: identity of findings, loading states, and what may not be claimed."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
from repomoor import checks, inventory
from repomoor.compare import compare
from repomoor.loading import NAMES, loading_state
from repomoor.output import compare_report


class Snapshots(unittest.TestCase):
    def snapshot(self, files: dict[str, str], start: str = "", agents: list[str] | None = None, prepare=None, **changes):
        """(check result, files present). `prepare(root)` can add links; `changes` overrides inventory fields."""
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            for rel, body in files.items():
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(body.encode("utf-8"))
            if prepare:
                prepare(root)
            inv = {**inventory.take_inventory(root), **changes}
            return checks.check(root, inv, start, agents or list(NAMES), False), set(inv["files"])

    def compare(self, before, after):
        (one, files_one), (two, files_two) = (x if isinstance(x, tuple) else self.snapshot(x) for x in (before, after))
        return compare(one, two, files_one, files_two)

    def codes(self, items):
        return [(f["code"], f["subject"]) for f in items if f["level"] != "note"]

    def transitions(self, result, agent):
        return {t["path"]: (t["before"], t["after"]) for t in next(a for a in result["agents"] if a["id"] == agent)["transitions"]}


class IdentityTests(Snapshots):
    def finding(self, **fields):
        base = {"level": "warning", "code": "missing-path", "path": "AGENTS.md", "message": "m", "subject": "a.ts"}
        return checks.finding(**{**base, **fields})

    def with_findings(self, *findings):
        result, files = self.snapshot({"AGENTS.md": "x\n"})
        return {**result, "findings": list(findings)}, files

    def test_line_wording_and_fix_are_not_identity(self):
        r = self.compare(self.with_findings(self.finding(line=3)), self.with_findings(self.finding(line=40, message="Completely new words 7.", fix="f")))
        self.assertEqual((r["new"], r["fixed"], r["existing"], r["status"]), ([], [], 1, "clean"))

    def test_each_identity_field_separates_findings(self):
        one = self.finding()
        for change in ({"subject": "b.ts"}, {"path": "docs/CLAUDE.md"}, {"agent": "codex"}, {"code": "broken-import"}):
            with self.subTest(change=change):
                r = self.compare(self.with_findings(one), self.with_findings(self.finding(**change)))
                self.assertEqual((len(r["new"]), len(r["fixed"])), (1, 1))
        scoped = {**one, "scope": "packages/db"}
        self.assertNotEqual(checks.identity(one), checks.identity(scoped))

    def test_names_that_differ_only_in_digits(self):
        text = "Edit `src/v1/api.ts` and `src/v2/api.ts`.\n`npm run test-1` then `npm run test-2`\n"
        before = {"AGENTS.md": text, "src/v2/api.ts": "", "package.json": '{"scripts": {"test-2": "x"}}'}
        after = {"AGENTS.md": text, "src/k.ts": "", "package.json": '{"scripts": {"other": "x"}}'}
        self.assertEqual(self.codes(self.compare(before, after)["new"]), [("missing-script", "test-2"), ("missing-path", "src/v2/api.ts")])

    def test_several_problems_in_one_file_stay_separate(self):
        text = "Edit `src/a.ts`.\nEdit `src/b.ts`.\n@docs/x.md\n"
        r = self.compare({"AGENTS.md": text, "src/a.ts": "", "src/b.ts": "", "docs/x.md": ""}, {"AGENTS.md": text, "src/k.ts": "", "docs/k.md": ""})
        self.assertEqual(sorted(self.codes(r["new"])), [("broken-import", "docs/x.md"), ("missing-path", "src/a.ts"), ("missing-path", "src/b.ts")])

    def test_many_old_problems_do_not_push_out_or_invent_new_ones(self):
        """A cap of 25 per file used to make problem 26 look new once problem 1 was fixed."""
        text = "".join(f"Edit `src/n{i}.ts`.\n" for i in range(60))
        r = self.compare({"AGENTS.md": text, "src/k": ""}, {"AGENTS.md": text, "src/k": "", "src/n0.ts": ""})
        self.assertEqual((r["new"], len(r["fixed"]), r["existing"]), ([], 1, 59 + 1))  # 59 paths and the note about Gemini

    def test_a_problem_that_moves_with_a_renamed_file_is_not_new(self):
        """trigger.dev d6a4257 renamed CLAUDE.md to AGENTS.md; an outdated path in it came along."""
        text = "Locks are in `src/locking.ts`.\n" + "x\n" * 250
        r = self.compare({"eng/CLAUDE.md": text, "eng/src/k": ""}, {"eng/AGENTS.md": text, "eng/src/k": ""})
        self.assertEqual((self.codes(r["new"]), r["fixed"], r["status"]), ([], [], "clean"))
        for after in ({"eng/CLAUDE.md": "ok\n", "eng/AGENTS.md": text}, {"eng/CLAUDE.md": "ok\n", "web/AGENTS.md": text.replace("src/", "eng/src/")}):
            r = self.compare({"eng/CLAUDE.md": text, "eng/src/k": "", "web/k": ""}, {**after, "eng/src/k": "", "web/k": ""})
            self.assertEqual([f for f in self.codes(r["new"]) if f[0] == "missing-path"], [] if "eng/AGENTS.md" in after else [("missing-path", "eng/src/locking.ts")])
        both = {"eng/CLAUDE.md": text, "eng/AGENTS.md": "a\n", "eng/src/k": ""}
        r = self.compare(both, {**both, "eng/CLAUDE.md": "ok\n", "eng/AGENTS.md": text})
        self.assertIn(("missing-path", "src/locking.ts"), self.codes(r["new"]))  # both files existed all along

    def test_every_public_field_is_still_there(self):
        result, _ = self.snapshot({"AGENTS.md": "a\n", "CLAUDE.md": "b\n"})
        self.assertLessEqual({"level", "code", "path", "line", "agent", "message", "fix"}, set(result["findings"][0]))


class SizeTests(Snapshots):
    LIMIT = 32 * 1024

    def test_material_worsening_is_a_regression_and_small_growth_is_not(self):
        base = {"AGENTS.md": "x" * (self.LIMIT + 100)}
        small = self.compare(base, {"AGENTS.md": "x" * (self.LIMIT + 700)})
        self.assertEqual((small["changed"], small["status"]), ([], "clean"))
        large = self.compare(base, {"AGENTS.md": "x" * (self.LIMIT + 20_000)})
        self.assertEqual([(c["change"], c["finding"]["code"]) for c in large["changed"]], [("worsened", "over-codex-limit")])
        self.assertEqual((large["new"], large["status"], large["regressions"]), ([], "regressed", 1))
        self.assertIn("Got worse", compare_report(large))
        better = self.compare({"AGENTS.md": "x" * (self.LIMIT + 20_000)}, base)
        self.assertEqual(([c["change"] for c in better["changed"]], better["status"]), (["improved"], "clean"))

    def test_crossing_the_limit_is_new_and_raising_it_is_not_worse(self):
        self.assertEqual(self.compare({"AGENTS.md": "x"}, {"AGENTS.md": "x" * (self.LIMIT + 1)})["new"][0]["code"], "over-codex-limit")
        config = {".codex/config.toml": "project_doc_max_bytes = 60000\n"}
        r = self.compare({"AGENTS.md": "x" * 50_000}, {"AGENTS.md": "x" * 61_000, **config})
        self.assertEqual([c["change"] for c in r["changed"]], ["improved"])

    def test_a_file_past_the_limit_is_not_loaded(self):
        big = {"AGENTS.md": "x" * self.LIMIT, "svc/AGENTS.md": "s\n"}
        result, files = self.snapshot(big, start="svc")
        codex = next(a for a in result["agents"] if a["id"] == "codex")
        self.assertEqual(loading_state(result, codex, "svc/AGENTS.md", files), "not_loaded")
        result, _ = self.snapshot({"AGENTS.md": "x" * (self.LIMIT + 5)})
        self.assertTrue(next(a for a in result["agents"] if a["id"] == "codex")["always"][0]["cut_off"])

    def test_only_the_sum_over_the_limit_is_a_warning(self):
        """Codex's guide and its settings page disagree on whether the limit is for all files or each one."""
        half = "x" * 20_000
        for files, level in (({"AGENTS.md": half, "svc/AGENTS.md": half}, "warning"), ({"AGENTS.md": half * 2, "svc/k": ""}, "error")):
            result, _ = self.snapshot(files, start="svc")
            self.assertEqual([f["level"] for f in result["findings"] if f["code"] == "over-codex-limit"], [level])

    def test_severity_change(self):
        one, files = self.snapshot({"AGENTS.md": "Edit `src/a.ts`.\n", "src/k": ""})
        two = copy.deepcopy(one)
        two["findings"][0]["level"], one["findings"][0]["level"] = "error", "warning"
        r = compare(one, two, files, files)
        self.assertEqual(([c["change"] for c in r["changed"]], r["status"]), (["severity-raised"], "regressed"))
        self.assertEqual(compare(two, one, files, files)["status"], "clean")


class LoadingTests(Snapshots):
    def test_every_transition(self):
        scoped, rule = "---\npaths: src/**\n---\nr\n", ".claude/rules/r.md"
        a = {"AGENTS.md": "a\n"}
        cases = [
            (rule, {**a, rule: "r\n"}, {**a, rule: scoped}, ("always", "conditional")),
            ("AGENTS.md", a, {**a, "CLAUDE.md": "c\n"}, ("always", "not_loaded")),
            ("AGENTS.md", a, {"main.py": ""}, ("always", "absent")),
            ("p/AGENTS.md", {"p/AGENTS.md": "p\n"}, {"p/AGENTS.md": "p\n", "CLAUDE.md": "c\n"}, ("conditional", "not_loaded")),
            (rule, {**a, rule: scoped}, a, ("conditional", "absent")),
            ("AGENTS.md", {"main.py": ""}, a, ("absent", "always")),
        ]
        for path, before, after, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(self.transitions(self.compare(before, after), "claude")[path], expected)

    def test_unknown_in_both_directions(self):
        a = {"AGENTS.md": "a\n"}
        def link(root):
            (root / "CLAUDE.md").symlink_to(root.parent / "elsewhere.md")
        try:
            linked = self.snapshot(a, prepare=link)
        except OSError:
            self.skipTest("symlinks unavailable")
        r = self.compare(a, linked)
        self.assertEqual(self.transitions(r, "claude")["AGENTS.md"], ("always", "unknown"))
        self.assertEqual((r["status"], r["new"]), ("incomplete", []))
        self.assertIn("incomplete", compare_report(r))
        self.assertEqual(self.transitions(self.compare(linked, a), "claude")["AGENTS.md"], ("unknown", "always"))

    def test_replacing_a_link_by_other_text_loses_the_shared_file(self):
        a = {"AGENTS.md": "Use tabs.\n"}
        try:
            linked = self.snapshot(a, prepare=lambda root: (root / "CLAUDE.md").symlink_to("AGENTS.md"))
        except OSError:
            self.skipTest("symlinks unavailable")
        r = self.compare(linked, {**a, "CLAUDE.md": "Be brief.\n"})
        self.assertEqual(self.transitions(r, "claude")["AGENTS.md"], ("always", "not_loaded"))
        self.assertEqual(self.codes(r["new"]), [("agents-md-hidden", "AGENTS.md")])

    def test_independent_losses_for_one_agent_are_all_reported(self):
        """One hidden AGENTS.md used to silence every other loss for the same agent."""
        one = self.snapshot({"CLAUDE.md": "@docs/security.md\n@AGENTS.md\n", "AGENTS.md": "a\n", "docs/security.md": "s\n"})
        two = self.snapshot({"CLAUDE.md": "hi\n", "AGENTS.md": "a\n", "docs/security.md": "s\n"})
        r = self.compare(one, two)
        for_claude = [f for f in r["new"] if f["agent"] == "claude"]
        self.assertEqual(sorted(self.codes(for_claude)), [("agents-md-hidden", "AGENTS.md"), ("instructions-lost", "docs/security.md")])

    def test_a_written_pointer_does_not_excuse_losing_the_automatic_load(self):
        files = {"AGENTS.md": "Read the closest `AGENTS.md`.\n", "db/AGENTS.md": "d\n"}
        r = self.compare(files, {**files, "CLAUDE.md": "@AGENTS.md\n"})
        self.assertEqual(self.codes(r["new"]), [("instructions-lost", "db/AGENTS.md")])

    def test_one_cause_is_reported_once(self):
        nested = {f"p{i}/AGENTS.md": "x\n" for i in range(30)}
        r = self.compare(nested, {**nested, "CLAUDE.md": "c\n"})
        lost = [f for f in r["new"] if f["agent"] == "claude" and f["level"] != "note"]
        self.assertEqual([f["code"] for f in lost], ["nested-agents-md-hidden"])
        self.assertIn("@AGENTS.md", lost[0]["fix"])
        self.assertIn("and 27 more", lost[0]["message"])
        more = self.compare({**nested, "CLAUDE.md": "c\n"}, {**nested, "CLAUDE.md": "c\n", "extra/AGENTS.md": "x\n"})
        self.assertEqual([c["change"] for c in more["changed"]], ["worsened"])  # one more folder nobody told Claude about

    def test_a_hidden_root_file_does_not_cover_for_hidden_nested_ones(self):
        files = {"AGENTS.md": "a\n", "db/AGENTS.md": "d\n"}
        r = self.compare(files, {**files, "CLAUDE.md": "c\n"})
        self.assertEqual([(f["code"], f["subject"]) for f in r["new"] if f["agent"] == "claude" and f["level"] != "note"],
                         [("agents-md-hidden", "AGENTS.md"), ("nested-agents-md-hidden", "")])
        half = self.compare(files, {**files, "CLAUDE.md": "@AGENTS.md\n"})
        self.assertEqual(self.codes(half["new"]), [("nested-agents-md-hidden", "")])
        fixed = self.compare(files, {**files, "CLAUDE.md": "@AGENTS.md\n", "db/CLAUDE.md": "@AGENTS.md\n"})
        self.assertEqual((fixed["status"], fixed["new"]), ("clean", []))

    def test_deleting_is_shown_but_is_not_a_problem_by_itself(self):
        r = self.compare({"AGENTS.md": "a\n", ".claude/rules/r.md": "r\n"}, {"AGENTS.md": "a\n"})
        self.assertEqual((r["status"], next(a for a in r["agents"] if a["id"] == "claude")["removed"]), ("clean", [".claude/rules/r.md"]))
        self.assertIn("- .claude/rules/r.md  deleted", compare_report(r))


class AgentMatchingTests(Snapshots):
    def test_order_does_not_matter(self):
        one, two = self.snapshot({"AGENTS.md": "a\n"}), self.snapshot({"AGENTS.md": "a\n"})
        two[0]["agents"].reverse()
        r = self.compare(one, two)
        self.assertEqual((r["status"], [a["transitions"] for a in r["agents"]]), ("clean", [[]] * 5))

    def test_missing_agent_is_incomplete_and_duplicate_is_refused(self):
        one, two = self.snapshot({"AGENTS.md": "a\n"}), self.snapshot({"AGENTS.md": "a\n"}, agents=["claude"])
        r = self.compare(one, two)
        self.assertEqual((r["status"], len(r["unverified"])), ("incomplete", 4))
        two[0]["agents"] *= 2
        with self.assertRaises(ValueError):
            self.compare(one, two)


class CompletenessTests(Snapshots):
    FILES = {"AGENTS.md": "Edit `src/gone.ts`.\n", "src/k": "", ".claude/rules/r.md": "r\n"}

    def test_a_file_missing_from_a_cut_off_scan_is_unknown_not_deleted(self):
        result, files = self.snapshot({"AGENTS.md": "a\n"}, truncated=True)
        r = self.compare(self.FILES, (result, files))
        claude = next(a for a in r["agents"] if a["id"] == "claude")
        self.assertEqual((claude["removed"], self.transitions(r, "claude")[".claude/rules/r.md"]), ([], ("always", "unknown")))
        self.assertEqual(r["status"], "incomplete")

    def test_checks_that_need_the_whole_project_are_neither_new_nor_fixed(self):
        cut = self.snapshot(self.FILES, truncated=True)
        for one, two in ((self.FILES, cut), (cut, self.FILES)):
            r = self.compare(one, two)
            self.assertEqual((self.codes(r["new"]), r["fixed"], r["status"]), ([], [], "incomplete"))
            self.assertIn("missing-path", [u["code"] for u in r["unverified"]])

    def test_a_cut_off_scan_does_not_invent_missing_scripts(self):
        result, _ = self.snapshot({"AGENTS.md": "`npm run lint`\n`make zz`\n", "package.json": '{"scripts": {}}', "Makefile": "a:\n"}, truncated=True)
        self.assertEqual([f["code"] for f in result["findings"] if f["code"].startswith("missing")], [])

    def test_a_file_that_became_unreadable_does_not_count_as_fixed(self):
        big = {**self.FILES, "AGENTS.md": self.FILES["AGENTS.md"] + "x" * 200_000}
        r = self.compare(self.FILES, big)
        self.assertEqual((r["fixed"], [f["code"] for f in r["new"]]), ([], ["unreadable"]))
        self.assertEqual(self.transitions(r, "codex")["AGENTS.md"], ("always", "unknown"))
        self.assertIn("missing-path", [u["code"] for u in r["unverified"]])

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 1)() == 0, "needs POSIX permissions and a normal user")
    def test_a_folder_that_cannot_be_listed_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d).resolve()
            (root / "AGENTS.md").write_text("a\n", encoding="utf-8")
            (root / "closed").mkdir()
            os.chmod(root / "closed", 0)
            try:
                result = checks.check(root, inventory.take_inventory(root), "", ["claude"], False)
            finally:
                os.chmod(root / "closed", 0o700)
        self.assertEqual([r["code"] for r in result["completeness"]["reasons"]], ["folder-unreadable"])

    def test_json_is_serialisable(self):
        json.dumps(self.compare(self.FILES, {"CLAUDE.md": "x\n"}))


if __name__ == "__main__":
    unittest.main()
