"""What each agent reads, and which findings are reported. One test per documented loading rule.

When a vendor changes its rules, change loading.py, docs/AGENT_FILES.md and the matching test here.
"""
from __future__ import annotations

import filecmp
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
from repomoor import checks, cli, inventory, loading

SCRIPT = BASE / "repomoor.py"
SKILL = BASE / "skills" / "check-agent-instructions"
ALL = list(loading.NAMES)


class Project(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve() / "demo"
        self.root.mkdir()


    def write(self, files: dict[str, str]) -> None:
        for rel, body in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")

    def check(self, files: dict[str, str] | None = None, start: str = "", agents: list[str] | None = None) -> dict:
        self.write(files or {})
        return checks.check(self.root, inventory.take_inventory(self.root), start, agents or ALL, agents is not None)

    def view(self, result: dict, agent: str) -> tuple[list[str], list[str], list[str]]:
        v = next(a for a in result["agents"] if a["id"] == agent)
        return [x["path"] for x in v["always"]], [x["path"] for x in v["when_relevant"]], [x["path"] for x in v["not_read"]]

    def codes(self, result: dict, *ignore: str) -> list[str]:
        skip = {"agent-reads-nothing", *ignore}
        return [f["code"] for f in result["findings"] if f["code"] not in skip]

    def run_cli(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8",
                              timeout=30, cwd=cwd, env=env, stdin=subprocess.DEVNULL)


class ClaudeTests(Project):
    def test_agents_md_alone_is_read(self):
        r = self.check({"AGENTS.md": "a\n", "pkg/AGENTS.md": "b\n"})
        self.assertEqual(self.view(r, "claude"), (["AGENTS.md"], ["pkg/AGENTS.md"], []))
        self.assertEqual(self.codes(r), [])

    def test_each_claude_file_hides_agents_md(self):
        for blocker in ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"):
            with self.subTest(blocker=blocker), tempfile.TemporaryDirectory() as d:
                self.root = Path(d).resolve()
                r = self.check({"AGENTS.md": "Use tabs.\n", blocker: "Be brief.\n", "pkg/AGENTS.md": "x\n"})
                self.assertEqual(self.view(r, "claude"), ([blocker], [], ["AGENTS.md", "pkg/AGENTS.md"]))
                self.assertEqual(self.codes(r), ["agents-md-hidden", "nested-agents-md-hidden"])
                fix = next(f["fix"] for f in r["findings"] if f["code"] == "agents-md-hidden")
                self.assertIn("@../AGENTS.md" if blocker.startswith(".claude/") else "@AGENTS.md", fix)

    def test_following_the_suggested_fix_clears_the_finding(self):
        r = self.check({"AGENTS.md": "Use tabs.\n", ".claude/CLAUDE.md": "Be brief.\n@../AGENTS.md\n"})
        self.assertEqual(self.view(r, "claude")[0], [".claude/CLAUDE.md", "AGENTS.md"])
        self.assertEqual(self.codes(r), [])

    def test_mention_in_words_is_not_an_import(self):
        for text in ("See `AGENTS.md`.\n", "See AGENTS.md\n", "`@AGENTS.md`\n", "```\n@AGENTS.md\n```\n", "<!-- @AGENTS.md -->\nhi\n"):
            with self.subTest(text=text):
                r = self.check({"AGENTS.md": "Use tabs.\n", "CLAUDE.md": text})
                self.assertEqual(self.codes(r), ["agents-md-hidden"])

    def test_import_chain_stops_after_four_hops_and_survives_cycles(self):
        self.write({"CLAUDE.md": "@a1.md\n", **{f"a{i}.md": f"@a{i + 1}.md\n" for i in range(1, 7)}})
        self.assertEqual(self.view(self.check(), "claude")[0], ["CLAUDE.md", "a1.md", "a2.md", "a3.md", "a4.md"])
        r = self.check({"CLAUDE.md": "@b.md\n", "b.md": "@CLAUDE.md\n"})
        self.assertEqual(self.view(r, "claude")[0], ["CLAUDE.md", "b.md"])

    def test_rules_with_and_without_paths(self):
        r = self.check({"AGENTS.md": "x\n", ".claude/rules/all.md": "always\n",
                        ".claude/rules/api/scoped.md": "---\npaths:\n  - \"src/**/*.ts\"\n---\nscoped\n"})
        always, later, _ = self.view(r, "claude")
        self.assertEqual((always, later), (["AGENTS.md", ".claude/rules/all.md"], [".claude/rules/api/scoped.md"]))

    def test_starting_in_a_subfolder(self):
        files = {"CLAUDE.md": "r\n", "api/CLAUDE.md": "a\n", "api/CLAUDE.local.md": "l\n", "api/tests/CLAUDE.md": "t\n", "web/CLAUDE.md": "w\n"}
        always, later, _ = self.view(self.check(files, start="api"), "claude")
        self.assertEqual(always, ["CLAUDE.md", "api/CLAUDE.md", "api/CLAUDE.local.md"])
        self.assertEqual(later, ["api/tests/CLAUDE.md"])

    def test_copies_are_reported_as_duplicates(self):
        body = "\n".join(f"- rule {i}" for i in range(10))
        r = self.check({"AGENTS.md": "# AGENTS.md\n" + body, "CLAUDE.md": "# CLAUDE.md\n" + body})
        self.assertEqual(self.codes(r), ["duplicate-instructions"])

    def test_symlink_inside_project_is_the_same_file(self):
        self.write({"AGENTS.md": "Use tabs.\n"})
        try:
            (self.root / "CLAUDE.md").symlink_to("AGENTS.md")
        except OSError:
            self.skipTest("symlinks unavailable")
        r = self.check()
        self.assertEqual(self.view(r, "claude")[0], ["CLAUDE.md"])
        self.assertEqual(self.codes(r), [])

    def test_symlink_leaving_project_is_never_read(self):
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "secret.md"
            secret.write_text("see `src/SECRET-NEVER-ECHO.md`\n", encoding="utf-8")
            try:
                (self.root / "CLAUDE.md").symlink_to(secret)
            except OSError:
                self.skipTest("symlinks unavailable")
            r = self.check({"AGENTS.md": f"@{secret.as_posix()}\n@../outside.md\n"})
            self.assertNotIn("SECRET-NEVER-ECHO", json.dumps(r))


    def nested(self, root_text: str, **more) -> tuple[str, int | None]:
        files = {"CLAUDE.md": "@AGENTS.md\n", "AGENTS.md": root_text, "db/AGENTS.md": "d\n", "web/AGENTS.md": "w\n", **more}
        found = [f for f in self.check(files)["findings"] if f["code"] == "nested-agents-md-hidden"]
        return (found[0]["level"], found[0]["measure"] and found[0]["measure"]["value"]) if found else ("", None)

    def test_written_pointers_to_folder_files(self):
        """Claude Code loads none of these by itself, but it may open a file that its instructions tell it to read."""
        for text in ("Before changing a package, read its `AGENTS.md` if it has one.\n", "Use the most-specific `AGENTS.md`.\n",
                     "Many packages have one. Locate and read the closest\n`AGENTS.md` before you edit.\n", "- `db/AGENTS.md` for the database\n- [web](web/AGENTS.md)\n"):
            with self.subTest(text=text):
                self.assertEqual(self.nested(text), ("note", None))
        self.assertEqual(self.nested("- `db/AGENTS.md` for the database\n"), ("warning", 1))  # web/ is not mentioned
        for text in ("Use tabs.\n", "# Every AGENTS.md\n", "Read the root `AGENTS.md` first.\n", "See `other/AGENTS.md` for each folder.\n", "Update AGENTS.md files.\n"):
            with self.subTest(text=text):
                self.assertEqual(self.nested(text), ("warning", 2))

    def test_a_folder_called_skills_counts_but_a_skill_does_not(self):
        self.assertEqual(self.nested("x\n", **{"src/skills/AGENTS.md": "s\n"}), ("warning", 3))
        self.assertEqual(self.nested("x\n", **{"src/skills/pdf/AGENTS.md": "s\n", "src/skills/pdf/SKILL.md": "s\n"}), ("warning", 3))

    def test_a_nested_link_and_its_target_are_one_file(self):
        """airbyte links 77 nested CLAUDE.md files to the AGENTS.md next to them; those were called not read."""
        self.write({"CLAUDE.md": "c\n", "db/AGENTS.md": "d\n"})
        try:
            (self.root / "db" / "CLAUDE.md").symlink_to("AGENTS.md")
        except OSError:
            self.skipTest("symlinks unavailable")
        r = self.check()
        self.assertEqual(self.view(r, "claude"), (["CLAUDE.md"], ["db/CLAUDE.md"], []))
        self.assertEqual(self.codes(r), [])

    def test_a_nested_file_brings_its_imports(self):
        r = self.check({"CLAUDE.md": "c\n", "db/CLAUDE.md": "@AGENTS.md\n", "db/AGENTS.md": "d\n"})
        self.assertEqual(self.view(r, "claude"), (["CLAUDE.md"], ["db/CLAUDE.md", "db/AGENTS.md"], []))


class OtherAgentTests(Project):
    def test_codex_takes_one_file_per_folder(self):
        r = self.check({"AGENTS.md": "a\n", "AGENTS.override.md": "o\n", "svc/AGENTS.md": "s\n", "svc/AGENTS.override.md": "\n"}, start="svc")
        self.assertEqual(self.view(r, "codex")[0], ["AGENTS.override.md", "svc/AGENTS.md"])  # empty override is skipped
        self.assertIn("override-hides-agents-md", self.codes(r))

    def test_codex_does_not_look_below_the_start_folder(self):
        always, later, unread = self.view(self.check({"AGENTS.md": "a\n", "svc/AGENTS.md": "s\n"}), "codex")
        self.assertEqual((always, later, unread), (["AGENTS.md"], [], ["svc/AGENTS.md"]))

    def test_codex_limit_and_project_settings(self):
        big = "x" * (32 * 1024)
        self.assertNotIn("over-codex-limit", self.codes(self.check({"AGENTS.md": big})))
        self.assertIn("over-codex-limit", self.codes(self.check({"AGENTS.md": big + "x"})))
        r = self.check({".codex/config.toml": 'project_doc_max_bytes = 65_536\nproject_doc_fallback_filenames = ["TEAM.md"]\n', "svc/TEAM.md": "t\n"}, start="svc")
        self.assertNotIn("over-codex-limit", self.codes(r))
        self.assertEqual(self.view(r, "codex")[0], ["AGENTS.md", "svc/TEAM.md"])

    def test_copilot_combines_files_and_needs_the_right_name(self):
        r = self.check({".github/copilot-instructions.md": "c\n", "AGENTS.md": "a\n", "CLAUDE.md": "@AGENTS.md\n", "GEMINI.md": "g\n",
                        ".github/instructions/ts.instructions.md": "---\napplyTo: '**/*.ts'\n---\nx\n", "a.ts": "",
                        ".github/instructions/lost.md": "x\n", ".github/instructions/none.instructions.md": "x\n"})
        always, later, unread = self.view(r, "copilot")
        self.assertEqual(always, [".github/copilot-instructions.md", "AGENTS.md", "CLAUDE.md", "GEMINI.md"])
        self.assertEqual(later, [".github/instructions/ts.instructions.md"])
        self.assertEqual(len(unread), 2)
        self.assertEqual(self.codes(r), ["rule-never-loads"] * 2)

    def test_cursor_rule_types(self):
        r = self.check({"AGENTS.md": "a\n", "CLAUDE.md": "@AGENTS.md\n", "web/AGENTS.md": "w\n", "web/CLAUDE.md": "@AGENTS.md\n", "src/a.ts": "",
                        ".cursor/rules/always.mdc": "---\nalwaysApply: true\n---\nx\n",
                        ".cursor/rules/glob.mdc": "---\nglobs: src/**\nalwaysApply: false\n---\nx\n",
                        ".cursor/rules/desc.mdc": "---\ndescription: API\nglobs:\nalwaysApply: false\n---\nx\n",
                        ".cursor/rules/manual.mdc": "x\n", ".cursor/rules/ignored.md": "x\n"})
        always, later, unread = self.view(r, "cursor")
        self.assertEqual(always, ["AGENTS.md", ".cursor/rules/always.mdc"])
        self.assertEqual(sorted(later), [".cursor/rules/desc.mdc", ".cursor/rules/glob.mdc", ".cursor/rules/manual.mdc", "web/AGENTS.md"])
        self.assertEqual(unread, [".cursor/rules/ignored.md", "CLAUDE.md"])
        cursor = next(a for a in r["agents"] if a["id"] == "cursor")
        self.assertIn("terminal version", cursor["note"])
        self.assertTrue(all("terminal version" in x["why"] for x in cursor["not_read"]))
        self.assertEqual(self.codes(r), ["rule-never-loads"])

    def test_copilot_rule_kept_from_the_cloud_agent_is_not_a_mistake(self):
        head = "---\napplyTo: '**'\nexcludeAgent: \"%s\"\n---\nx\n"
        r = self.check({"AGENTS.md": "a\n", "a.ts": "",
                        ".github/instructions/review.instructions.md": head % "cloud-agent",
                        ".github/instructions/agent.instructions.md": head % "code-review"})
        _, later, unread = self.view(r, "copilot")
        self.assertEqual(later, [".github/instructions/agent.instructions.md"])
        self.assertEqual(unread, [".github/instructions/review.instructions.md"])
        self.assertEqual(self.codes(r), [])

    def test_older_ways_to_keep_a_copilot_rule_from_the_agent_are_not_certain(self):
        for value in ("'coding-agent'", "coding-agent", "['coding-agent']", '["coding-agent", "code-review"]', "\n  - coding-agent", '["cloud-agent"]'):
            with self.subTest(value=value):
                path = ".github/instructions/review.instructions.md"
                r = self.check({"AGENTS.md": "a\n", "a.ts": "", path: f"---\napplyTo: '**'\nexcludeAgent: {value}\n---\nx\n"})
                copilot = next(a for a in r["agents"] if a["id"] == "copilot")
                self.assertEqual([(x["path"], x["at_start"]) for x in copilot["uncertain"]], [(path, False)])
                self.assertIn("excludeAgent", copilot["when_relevant"][0]["when"])
                self.assertEqual(self.codes(r), [])

    def test_gemini_default_and_configured_names(self):
        r = self.check({"AGENTS.md": "a\n"})
        self.assertEqual(self.view(r, "gemini"), ([], [], ["AGENTS.md"]))
        r = self.check({".gemini/settings.json": '{"context": {"fileName": ["AGENTS.md", "GEMINI.md"]}}'})
        self.assertEqual(self.view(r, "gemini")[0], ["AGENTS.md"])
        for broken in ("{nope", "[" * 2000, '{"context": 3}', '{"context": {"fileName": [1]}}'):
            r = self.check({".gemini/settings.json": broken})
            self.assertEqual(self.view(r, "gemini")[0], [])

    def test_blind_agent_is_a_note_unless_asked_for(self):
        levels = lambda r: [f["level"] for f in r["findings"] if f["code"] == "agent-reads-nothing"]
        self.assertEqual(levels(self.check({"CLAUDE.md": "a\n"})), ["note"] * 3)
        self.assertEqual(levels(self.check(agents=["claude", "codex"])), ["warning"])

    def test_every_documented_agent_has_a_view_docs_and_a_section(self):
        self.assertEqual(set(loading.VIEWS), set(loading.NAMES))
        self.assertEqual(set(loading.DOCS), set(loading.NAMES))
        page = (BASE / "docs" / "AGENT_FILES.md").read_text(encoding="utf-8")
        for url in loading.DOCS.values():
            self.assertIn(url, page)
        self.assertIn(loading.VERIFIED, page)
        for code in checks.FINDING_CODES:
            self.assertIn(f"`{code}`", page)


class TruthTests(Project):
    def test_a_submodule_that_was_not_downloaded_is_not_known(self):
        files = {".gitmodules": '[submodule "lib"]\n\tpath = engine/lib\n\turl = https://example.com/lib.git\n',
                 "engine/own.txt": "", "CLAUDE.md": "@engine/lib/RULES.md\nSee `engine/lib/src/a.c` and `engine/libs/b.c`.\n",
                 ".claude/rules/lib.md": "---\npaths: engine/lib/**\n---\nx\n"}
        r = self.check(files)
        self.assertEqual([(f["code"], f["subject"]) for f in r["findings"] if f["code"] != "agent-reads-nothing"], [("missing-path", "engine/libs/b.c")])
        self.assertFalse(next(a for a in r["agents"] if a["id"] == "claude")["contents_known"])
        (self.root / ".gitmodules").write_bytes(files[".gitmodules"].replace("\n", "\r\n").encode())  # as on Windows
        self.assertEqual(inventory.take_inventory(self.root)["submodules"], {"engine/lib"})
        r = self.check({"engine/lib/other.c": ""})  # downloaded: now everything about it can be checked
        self.assertEqual(sorted(self.codes(r)), ["broken-import", "missing-path", "missing-path"])
        self.assertTrue(next(a for a in r["agents"] if a["id"] == "claude")["contents_known"])

    def test_missing_paths_scripts_and_targets(self):
        r = self.check({"AGENTS.md": "Edit `src/old/api.ts` first.\nRun `npm run tset` and `npm run test`.\n```sh\nmake lnt\nmake lint\n```\nRead [guide](docs/guide.md).\n",
                        "src/new/api.ts": "", "package.json": '{"scripts": {"test": "x"}}', "Makefile": "lint:\n\techo\n"})
        got = {(f["code"], f["line"]) for f in r["findings"] if f["code"].startswith("missing")}
        self.assertEqual(got, {("missing-path", 1), ("missing-script", 2), ("missing-make-target", 4), ("missing-path", 7)})
        self.assertIn("src/new/api.ts", next(f["fix"] for f in r["findings"] if f["line"] == 1))

    def test_quiet_when_it_cannot_be_sure(self):
        """Each line was a false alarm on a real repository or is close to one."""
        self.write({"package.json": '{"name": "x", "scripts": {"build:web": "x"}, "devDependencies": {"eslint": "1"}}', ".gitignore": "out/\n*.local.json\n",
                    "src/app/main.ts": "", "web/src/components/Button.tsx": "", "pnpm-lock.yaml": "", "docs/x.md": ""})
        for line in ("Use `src/foo/bar.py` for code", "Do not edit `src/generated/api.ts`", "Create `src/app/new.ts`", "See `components/Button.tsx`",
                     "Import `src/app/main`", "`and/or` `origin/main` `application/json` `feature/login`", "`github.com/a/b.git`", "Look in `out/report.html`",
                     "Built to `dist/index.js`", "`src/**/*.ts` and `src/{a,b}.ts` and `src/<name>.ts`", "`.claude/settings.json` (project)",
                     "Saved to `src/screenshots/`", "Lives in the infra repository under `docs/specs/a.md`", "`@scope/pkg/file.js` `/etc/hosts.txt` `~/x/y.md`",
                     "`npm run build:*`", "`npm run <script>`", "`yarn run eslint`", "`bun run src/x.ts`", "`make test`", "Run `bun run build:web`",
                     "`npm run typecheck` creates a report", "`src/app/main.ts:12`", "Email [me](mailto:a@b.co) or [here](#top) [w](https://x.y/z.md)"):
            with self.subTest(line=line):
                self.assertEqual(self.codes(self.check({"AGENTS.md": line + "\n"})), [])

    def test_paths_resolve_from_file_owner_and_root(self):
        r = self.check({"pkg/AGENTS.md": "`src/a.ts` and `pkg/src/a.ts`\n", "pkg/src/a.ts": "", "pkg/.claude/rules/r.md": "`src/a.ts`\n"})
        self.assertEqual(self.codes(r), [])

    def test_broken_import(self):
        r = self.check({"CLAUDE.md": "@docs/gone.md\n@someone please look, npm i @scope/pkg\nmail a@b.md\n"})
        self.assertEqual([(f["code"], f["line"]) for f in r["findings"] if f["level"] == "error"], [("broken-import", 1)])

    def test_wrong_package_manager_only_for_installs(self):
        base = {"package.json": '{"scripts": {"dev": "x"}}', "pnpm-lock.yaml": ""}
        self.assertEqual(self.codes(self.check({**base, "AGENTS.md": "```\nnpm install\n```\n"})), ["wrong-package-manager"])
        self.assertEqual(self.codes(self.check({"AGENTS.md": "`npm run dev`, `npm install -g x`\n"})), [])

    def test_name_case(self):
        r = self.check({"pkg/claude.md": "x\n", "docs/agents.md": "about agents\n", ".claude/skills/s/references/agents.md": "x\n"})
        self.assertEqual([f["path"] for f in r["findings"] if f["code"] == "name-case"], ["pkg/claude.md"])

    def test_oversized_file_is_reported(self):
        self.assertIn("unreadable", self.codes(self.check({"AGENTS.md": "x" * 200_000})))

    def test_hostile_text_stays_fast(self):
        """Several of these once took over a minute. Now each takes under a second on a laptop; the limit
        leaves room for CI machines that are several times slower."""
        size = 180_000
        repeated = ("`", "[", "](", "](<", "](a#", "@", "\\ ", "<!--", "a/", "make ", "`a` ", "`src/a-", "`src/x.ts` ", "`npm run zz` ",
                    "`make zz` ", "[a](src/x.ts) ", "a: ", "`src/q.ts`\n", "never `npm run zz`\n")
        cases = [(unit * (size // len(unit) + 1))[:size] for unit in repeated]
        cases.append("---\n" + "a: b\n" * 30_000)
        cases.append("".join(f"never `src/n{i}.ts`\n" for i in range(8_000)))
        self.write({"package.json": '{"scripts": {"a": "b"}}', "Makefile": "a " * 80_000, "src/k.ts": ""})
        for body in cases:
            begin = time.monotonic()
            self.check({"AGENTS.md": body, "CLAUDE.md": body})
            self.assertLess(time.monotonic() - begin, 15, body[:14])

    def test_deep_folder_does_not_starve_siblings(self):
        """v0.1 went depth first and missed whole projects next to one huge folder."""
        self.write({f"zz/data/f{i}.txt": "" for i in range(150)} | {"api/main.py": "x\n"})
        self.assertEqual(cli.enumerate_repo(self.root, 100, 6)["source_counts"], {"Python": 1})


class CommandTests(Project):
    def test_default_command_is_read_only(self):
        self.write({"AGENTS.md": "a\n", "CLAUDE.md": "b\n"})
        before = sorted(p.name for p in self.root.rglob("*"))
        out = self.run_cli(str(self.root))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Claude Code does not load AGENTS.md", out.stdout)
        self.assertEqual(sorted(p.name for p in self.root.rglob("*")), before)

    def test_strict_agents_and_from(self):
        self.write({"AGENTS.md": "a\n", "CLAUDE.md": "b\n", "svc/x.py": ""})
        self.assertEqual(self.run_cli(str(self.root), "--strict").returncode, 1)
        self.assertEqual(self.run_cli(str(self.root), "--strict", "--agents", "codex").returncode, 0)
        self.assertEqual(json.loads(self.run_cli(str(self.root), "--json", "--from", "svc").stdout)["start"], "svc")
        for bad in (("--agents", "nope"), ("--agents", ","), ("--from", ".."), ("--from", "missing")):
            self.assertEqual(self.run_cli(str(self.root), *bad).returncode, 2, bad)

    def test_github_annotations_are_relative_and_escaped(self):
        self.write({"AGENTS.md": "a\n", "CLAUDE.md": "b\n"})
        out = self.run_cli("demo", "--github", "--agents", "claude", cwd=self.root.parent).stdout
        self.assertTrue(out.startswith("::warning file=demo/CLAUDE.md,title=RepoMoor agents-md-hidden::"), out)
        from repomoor.output import github_annotations
        nasty = {"findings": [checks.finding("warning", "missing-path", "a,b:c\n::error::x", "m\n::error::y")]}
        self.assertEqual(github_annotations(nasty).count("\n"), 0)

    def test_control_characters_are_not_printed(self):
        from repomoor.output import _clean
        self.assertEqual(_clean("a\x1b[31mb"), "a?[31mb")

    def test_names_the_console_cannot_encode(self):
        self.write({"\u65e5\u672c/AGENTS.md": "x\n"})
        env = {**os.environ, "PYTHONIOENCODING": "ascii"}
        out = subprocess.run([sys.executable, str(SCRIPT), str(self.root)], capture_output=True, timeout=30, env=env)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_starter_uses_only_proven_commands(self):
        self.write({"package.json": '{"scripts": {"test": "echo \\"Error: no test specified\\"", "lint": "x", "secret": "TOKEN=abc"}}', "pnpm-lock.yaml": ""})
        out = self.run_cli("starter", str(self.root)).stdout
        self.assertIn("pnpm run lint", out)
        self.assertNotRegex(out, r"run test|secret|TOKEN")
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_starter_write_never_competes_with_existing_instructions(self):
        self.write({"pkg/CLAUDE.md": "x\n"})
        self.assertEqual(self.run_cli("starter", str(self.root), "--write").returncode, 1)
        self.assertFalse((self.root / "AGENTS.md").exists())
        (self.root / "pkg/CLAUDE.md").unlink()
        self.assertEqual(self.run_cli("starter", str(self.root), "--write").returncode, 0)
        first = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(self.run_cli("starter", str(self.root), "--write").returncode, 1)
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8"), first)

    def test_old_command_lines_still_reach_the_advisor(self):
        self.assertIn("read-only", self.run_cli(str(self.root), "--doctor").stdout)
        self.assertIn("Recommendation preview", self.run_cli("advise", str(self.root), "--non-interactive").stdout)

    def test_this_repository_passes_its_own_check(self):
        out = self.run_cli(str(BASE), "--strict")
        self.assertEqual(out.returncode, 0, out.stdout)


class CompareTests(Project):
    BASE = {"AGENTS.md": "Use tabs. Edit `src/api.ts`. See `src/old/gone.ts`.\n", "src/api.ts": "", "package.json": '{"scripts": {"test": "x"}}'}

    def compare(self, before: dict[str, str], after: dict[str, str], *args: str) -> tuple[int, dict]:
        with tempfile.TemporaryDirectory() as d:
            for name, files in (("a", before), ("b", after)):
                self.root = Path(d).resolve() / name
                self.root.mkdir()
                self.write(files)
            out = self.run_cli("compare", str(Path(d) / "a"), str(Path(d) / "b"), "--json", *args)
            self.assertEqual(out.stderr, "")
            return out.returncode, json.loads(out.stdout)

    def new(self, before, after, *args):
        return [(f["code"], f["path"]) for f in self.compare(before, after, *args)[1]["new"] if f["level"] != "note"]

    def test_old_problems_do_not_block_an_unrelated_change(self):
        code, result = self.compare(self.BASE, {**self.BASE, "AGENTS.md": "New first line.\n\n" + self.BASE["AGENTS.md"], "src/b.ts": ""}, "--strict")
        self.assertEqual((code, result["new"], result["fixed"]), (0, [], []))

    def test_names_that_differ_only_in_a_number_are_different_problems(self):
        base = {"AGENTS.md": "Edit `src/v1/api.ts`.\nEdit `src/v2/api.ts`.\n", "src/v2/api.ts": ""}
        _, result = self.compare(base, {"AGENTS.md": base["AGENTS.md"], "src/k.ts": ""})
        self.assertEqual([f["line"] for f in result["new"]], [2])

    def test_growing_an_already_long_file_is_not_a_new_problem(self):
        self.assertEqual(self.compare({"AGENTS.md": "x\n" * 300}, {"AGENTS.md": "x\n" * 310})[1]["new"], [])

    def test_new_claude_file_hides_shared_instructions(self):
        code, result = self.compare(self.BASE, {**self.BASE, "CLAUDE.md": "Be brief.\n"}, "--strict")
        self.assertEqual(code, 1)
        self.assertEqual([f["code"] for f in result["new"]], ["agents-md-hidden"])  # said once, not twice
        claude = next(a for a in result["agents"] if a["id"] == "claude")
        self.assertEqual(([x["path"] for x in claude["lost"]], claude["gained"]), (["AGENTS.md"], ["CLAUDE.md"]))

    def test_code_rename_outdates_the_instructions(self):
        after = {**self.BASE, "src/http.ts": ""}
        del after["src/api.ts"]
        self.assertEqual(self.new(self.BASE, after), [("missing-path", "AGENTS.md")])

    def test_removed_script_outdates_the_instructions(self):
        base = {**self.BASE, "AGENTS.md": "Run `npm run test`.\n"}
        self.assertEqual(self.new(base, {**base, "package.json": '{"scripts": {"check": "x"}}'}), [("missing-script", "AGENTS.md")])

    def test_renaming_the_file_leaves_other_agents_with_nothing(self):
        got = self.new({"AGENTS.md": "x\n"}, {"CLAUDE.md": "x\n"})
        self.assertEqual(got, [("instructions-lost", "")] * 2)  # Codex and Cursor; Copilot reads both names

    def test_an_import_that_disappears_is_reported(self):
        base = {"CLAUDE.md": "@docs/style.md\n", "docs/style.md": "s\n"}
        self.assertEqual(self.new(base, {**base, "CLAUDE.md": "Be brief.\n"}, "--agents", "claude"), [("instructions-lost", "docs/style.md")])

    def test_deliberate_changes_are_not_problems(self):
        rule = {".claude/rules/api.md": "x\n", "AGENTS.md": "a\n"}
        scoped = {**rule, ".claude/rules/api.md": "---\npaths: src/**\n---\nx\n", "src/a.ts": ""}
        self.assertEqual(self.new(rule, scoped), [])  # now loads only when relevant
        self.assertEqual(self.new({"AGENTS.md": "x\n"}, {"main.py": ""}), [])  # all instructions deleted
        self.assertEqual(self.new({"main.py": ""}, {"AGENTS.md": "x\n"}), [])

    def test_fixing_a_problem_is_shown(self):
        _, result = self.compare({**self.BASE, "CLAUDE.md": "Hi.\n"}, {**self.BASE, "CLAUDE.md": "@AGENTS.md\nHi.\n"})
        self.assertEqual([f["code"] for f in result["fixed"]], ["agents-md-hidden"])
        self.assertEqual(result["new"], [])

    def test_folder_that_is_new_in_the_change(self):
        self.assertEqual(self.compare({"x.py": ""}, {"svc/AGENTS.md": "s\n"}, "--from", "svc")[0], 0)

    def test_text_and_annotations(self):
        self.write({"a/AGENTS.md": "x\n", "b/AGENTS.md": "x\n", "b/CLAUDE.md": "y\n"})
        text = self.run_cli("compare", "a", "b", cwd=self.root).stdout
        self.assertIn("x AGENTS.md  no longer loaded", text)
        self.assertIn("No change for Codex", text)
        self.assertIn("file=b/CLAUDE.md,", self.run_cli("compare", "a", "b", "--github", cwd=self.root).stdout)


class PackagingTests(unittest.TestCase):
    def test_skill_copy_is_current(self):
        source, copy = BASE / "src" / "repomoor", SKILL / "scripts" / "repomoor"
        names = sorted(p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        copied = sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*") if p.is_file() and "__pycache__" not in p.parts)
        self.assertEqual(names, copied, "run: python3 scripts/sync-skill.py")
        for name in names:
            self.assertTrue(filecmp.cmp(source / name, copy / name, shallow=False), f"{name} differs; run: python3 scripts/sync-skill.py")

    def test_skill_runs_on_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            out = subprocess.run([sys.executable, "-B", str(SKILL / "scripts" / "repomoor.py"), d, "--json"], capture_output=True, text=True, timeout=30)
            self.assertEqual(json.loads(out.stdout)["schema_version"], 1, out.stderr)

    def test_skill_header_follows_the_specification(self):
        meta, _ = loading.frontmatter((SKILL / "SKILL.md").read_text(encoding="utf-8"))
        self.assertEqual(meta["name"], SKILL.name)
        self.assertRegex(meta["name"], r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertLessEqual(len(meta["description"]), 1024)

    def test_versions_agree(self):
        plugin = json.loads((BASE / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        market = json.loads((BASE / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["plugins"][0]["name"], plugin["name"])
        project = re.search(r'(?m)^version = "([^"]+)"', (BASE / "pyproject.toml").read_text(encoding="utf-8")).group(1)
        self.assertEqual({plugin["version"], project}, {cli.VERSION})


if __name__ == "__main__":
    unittest.main()
