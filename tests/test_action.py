"""Runs scripts/action.sh, the real GitHub Action, against real local Git repositories."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
AGENTS = "Edit `src/api.ts`.\nSee `src/old/gone.ts`.\n"


@unittest.skipIf(os.name == "nt" or not shutil.which("bash") or not shutil.which("git"), "needs bash and git; CI runs the Action itself on Windows")
class ActionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.top = Path(self._tmp.name).resolve()
        self.origin = self.top / "origin"
        self.origin.mkdir()
        self.temp = self.top / "tmp"
        self.temp.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "uploadpack.allowAnySHA1InWant", "true")
        self.commit("base", {"AGENTS.md": AGENTS, "src/api.ts": "", "svc/AGENTS.md": "s\n"})
        self.git("switch", "-q", "-c", "feature")
        self.head = self.commit("change", {"CLAUDE.md": "Be brief.\n", "fresh/AGENTS.md": "f\n"})
        self.git("switch", "-q", "main")
        self.base = self.commit("meanwhile on main", {"AGENTS.md": AGENTS + "See `src/also/gone.ts`.\n"})
        self.git("switch", "-q", "--detach")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "feature")
        self.merge = self.git("rev-parse", "HEAD")
        self.git("branch", "pull", self.merge)
        self.git("switch", "-q", "main")
        # Counts how often RepoMoor itself is started.
        shims = self.top / "bin"
        shims.mkdir()
        self.log = self.top / "runs.log"
        (shims / "python3").write_text(f'#!/bin/sh\necho "$@" >> "{self.log}"\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
        os.chmod(shims / "python3", 0o755)
        self.path = f"{shims}{os.pathsep}{os.environ['PATH']}"

    def git(self, *args: str, cwd: Path | None = None) -> str:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        return subprocess.run(["git", *identity, *args], cwd=cwd or self.origin, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, message: str, files: dict[str, str]) -> str:
        for rel, body in files.items():
            (self.origin / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.origin / rel).write_text(body, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def checkout(self, branch: str = "pull", *options: str) -> Path:
        target = self.top / "work"
        self.git("clone", "-q", *(options or ("--depth", "1")), "-b", branch, f"file://{self.origin}", str(target), cwd=self.top)
        return target

    def act(self, work: Path, **env: str):
        summary, output = self.top / "summary.md", self.top / "output.txt"
        for file in (summary, output):
            file.write_text("", encoding="utf-8")
        event = {"BASE_SHA": self.base, "HEAD_SHA": self.head}
        result = subprocess.run(["bash", str(BASE / "scripts" / "action.sh")], cwd=work, capture_output=True, text=True, timeout=60, env={
            **{k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITHUB_", "INPUT_"))}, "PATH": self.path, "TMPDIR": str(self.temp),
            "GITHUB_ACTION_PATH": str(BASE), "GITHUB_WORKSPACE": str(work), "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_OUTPUT": str(output), **event, **env})
        self.runs = [x for x in self.log.read_text(encoding="utf-8").splitlines() if "repomoor.py" in x] if self.log.exists() else []
        self.summary, self.mode = summary.read_text(encoding="utf-8"), output.read_text(encoding="utf-8").strip()
        if work.is_dir():  # nothing may be left behind, whatever happened
            self.assertEqual(len(self.git("worktree", "list", cwd=work).splitlines()), 1)
        self.assertEqual(list(self.temp.iterdir()), [])
        return result

    def test_pull_request_merge_checkout(self):
        result = self.act(self.checkout())
        self.assertEqual((result.returncode, self.mode, len(self.runs)), (1, "mode=comparison", 1), result.stdout + result.stderr)
        for code in ("agents-md-hidden", "nested-agents-md-hidden"):  # the root file, and the one in svc/
            self.assertEqual(result.stdout.count(f"::warning file=CLAUDE.md,title=RepoMoor {code}::"), 1)
        for text in (result.stdout, self.summary):
            self.assertIn("Claude Code does not load AGENTS.md, because CLAUDE.md exists.", text)
            self.assertNotIn("gone.ts", text)  # old problems, and those main gained meanwhile
        self.assertIn(f"Compared with the target branch at {self.base[:7]}", self.summary)
        self.assertNotIn("::", self.summary)

    def test_head_checkout_compares_from_where_the_branch_started(self):
        for options in ((), ("--single-branch",)):  # shallow, then full
            with self.subTest(options=options):
                work = self.checkout("feature", *options)
                result = self.act(work)
                self.assertEqual((result.returncode, self.mode), (1, "mode=comparison"), result.stdout + result.stderr)
                self.assertNotIn("also/gone.ts", result.stdout)
                self.assertIn("where the branch started", self.summary)
                shutil.rmtree(work)

    def test_a_full_clone_keeps_its_history(self):
        work = self.checkout("pull", "--single-branch")
        before = self.git("rev-list", "--count", "HEAD", cwd=work)
        self.act(work)
        self.assertEqual((self.git("rev-parse", "--is-shallow-repository", cwd=work), self.git("rev-list", "--count", "HEAD", cwd=work)), ("false", before))

    def test_a_merge_commit_that_is_not_the_pull_request_merge_is_not_trusted(self):
        result = self.act(self.checkout(), HEAD_SHA="0" * 40)
        self.assertEqual(self.mode, "mode=comparison", result.stdout)
        self.assertNotIn(f"with the target branch at {self.base[:7]}.", self.summary)

    def test_missing_base(self):
        work = self.checkout("feature")
        self.git("remote", "set-url", "origin", str(self.top / "nowhere"), cwd=work)
        result = self.act(work)
        self.assertEqual((result.returncode, self.mode, len(self.runs)), (0, "mode=full-check-instead-of-comparison", 1), result.stdout + result.stderr)
        self.assertIn("Nothing was compared", self.summary)
        self.assertIn("gone.ts", result.stdout)
        self.log.unlink()
        result = self.act(work, INPUT_MISSING_BASE="fail")
        self.assertEqual((result.returncode, self.mode, self.runs), (3, "mode=comparison-unavailable", []))

    def test_without_a_pull_request_it_checks_everything(self):
        result = self.act(self.checkout(), BASE_SHA="", HEAD_SHA="")
        self.assertEqual((result.returncode, self.mode, len(self.runs)), (1, "mode=full-check", 1))
        self.assertIn("gone.ts", result.stdout)
        self.assertEqual(self.act(self.top / "work", BASE_SHA="", INPUT_STRICT="false").returncode, 0)
        self.assertEqual(self.act(self.top / "work", INPUT_COMPARE="false").returncode, 1)
        self.assertEqual(self.mode, "mode=full-check")

    def test_nested_and_new_project_folders(self):
        work = self.checkout()
        self.assertEqual(self.act(work, INPUT_PATH="svc").returncode, 0)
        self.assertEqual(self.mode, "mode=comparison")
        result = self.act(work, INPUT_PATH="fresh")
        self.assertEqual((result.returncode, self.mode), (0, "mode=comparison"), result.stdout + result.stderr)
        self.assertIn("+ AGENTS.md", result.stdout)

    def test_contracts_are_checked_in_the_same_run(self):
        contract = '{"schema_version": 1, "contracts": [{"id": "shared", "kind": "instruction_loaded", "agents": ["claude"], "path": "AGENTS.md", "required_state": "always"}]}'
        self.commit("contracts", {".repomoor/contracts.json": contract})
        self.base = self.git("rev-parse", "HEAD")
        self.git("switch", "-q", "--detach")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "feature")
        self.git("branch", "-f", "pull", "HEAD")
        self.git("switch", "-q", "main")
        work = self.checkout()
        result = self.act(work)
        self.assertEqual((result.returncode, self.mode, len(self.runs)), (1, "mode=comparison", 1), result.stdout + result.stderr)
        self.assertIn("BROKE shared  claude", self.summary)
        self.assertIn("title=RepoMoor contract shared::", result.stdout)
        self.log.unlink()
        result = self.act(work, BASE_SHA="", HEAD_SHA="")
        self.assertEqual((result.returncode, len(self.runs)), (1, 1))
        self.assertIn("FAIL  shared  claude", self.summary)
        (work / ".repomoor/contracts.json").write_text("{", encoding="utf-8")
        result = self.act(work, BASE_SHA="", HEAD_SHA="")
        self.assertEqual(result.returncode, 2)
        self.assertIn("contract file is not usable", self.summary)

    def test_bad_inputs_fail_before_anything_runs(self):
        work = self.checkout()
        (work / "out").symlink_to(self.top)
        for env in ({"INPUT_PATH": ".."}, {"INPUT_PATH": "out"}, {"INPUT_PATH": "missing"}, {"INPUT_PATH": "/"}, {"INPUT_STRICT": "yes"},
                    {"INPUT_COMPARE": "ture"}, {"INPUT_MISSING_BASE": "ignore"}, {"BASE_SHA": "--upload-pack=x"}):
            with self.subTest(env=env):
                result = self.act(work, **env)
                self.assertEqual((result.returncode, self.mode, self.runs), (2, "mode=failed", []), result.stdout)
                self.assertIn("::error::", result.stdout)
        self.assertEqual((self.act(work, INPUT_AGENTS="nobody").returncode, self.mode), (2, "mode=failed"))

    def test_repository_text_cannot_issue_commands_or_leave_the_summary_block(self):
        self.git("switch", "-q", "feature")
        self.commit("evil", {"AGENTS.md": "`npm run a::error::x`\n", "package.json": '{"scripts": {"b": "x"}}', "~~~~~~~~~~/AGENTS.md": "x\n"})
        result = self.act(self.checkout("feature"), HEAD_SHA="")
        begin = re.search(r"::stop-commands::(\w{32})\n", result.stdout)
        end = result.stdout.index(f"::{begin.group(1)}::")
        self.assertIn("::error::x", result.stdout[begin.end():end])
        commands = [x for x in result.stdout[end:].splitlines() if x.lstrip().startswith("::")][1:]
        self.assertTrue(commands)
        for line in commands:  # only RepoMoor's own annotations, with the repository's text escaped
            self.assertRegex(line, r"^::(error|warning|notice) (file=[^:]*,)?title=RepoMoor [a-z-]+::")
        self.assertEqual(sum(x.startswith("~~~~~~~~~~") for x in self.summary.splitlines()), 2)

    def test_the_action_file_passes_every_input(self):
        text = (BASE / "action.yml").read_text(encoding="utf-8")
        declared = set(re.findall(r"(?m)^  ([a-z-]+):\n    description", text.split("outputs:")[0]))
        self.assertEqual(declared, set(re.findall(r"\$\{\{ inputs\.([a-z-]+) \}\}", text)))
        self.assertNotIn("${{", text.split("run: ")[1])


if __name__ == "__main__":
    unittest.main()
