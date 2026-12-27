"""Evidence from real sessions: what may be concluded from it, and what must never be kept."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
from repomoor import evidence, inventory, loading
from repomoor.checks import completeness

SHARED = {"id": "shared", "kind": "instruction_loaded", "agents": ["claude"], "path": "AGENTS.md", "required_state": "always"}
SECRET = "SECRET-NEVER-KEEP"


class EvidenceCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.top = Path(self._tmp.name).resolve()
        self.root = self.top / "p"
        self.root.mkdir()
        self.log = self.top / "log.jsonl"

    def write(self, files: dict[str, str]) -> None:
        for rel, body in files.items():
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_bytes(body.encode("utf-8"))

    def files(self) -> loading.Files:
        return loading.Files(self.root, inventory.take_inventory(self.root))

    def contracts(self, *items) -> None:
        self.write({".repomoor/contracts.json": json.dumps({"schema_version": 1, "contracts": list(items)})})

    def record(self, rel: str, reason: str = "session_start", session: str = "s1", cwd: str = "", **more) -> dict:
        """One record in the format of https://code.claude.com/docs/en/hooks#instructionsloaded"""
        return {"session_id": session, "transcript_path": f"/Users/someone/.claude/{SECRET}.jsonl", "cwd": str(self.root / cwd) if cwd else str(self.root),
                "hook_event_name": "InstructionsLoaded", "file_path": str(self.root / rel), "memory_type": "Project", "load_reason": reason, **more}

    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(BASE / "repomoor.py"), *args], cwd=self.top, capture_output=True, text=True, encoding="utf-8",
                              timeout=30, env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def make(self, *records, options=("--startup-complete", "--agent-version", "2.1.350 (Claude Code)")) -> dict:
        self.log.write_text("".join(json.dumps(r) for r in records), encoding="utf-8")  # no line breaks, as cat >> leaves them
        out = self.run_cli("evidence", "log.jsonl", "p", *options)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.write({".repomoor/e.json": out.stdout})
        return json.loads(out.stdout)

    def verify(self, *options) -> tuple[int, dict]:
        out = self.run_cli("verify", "p", "--evidence", ".repomoor/e.json", "--json", "--strict", *options)
        return out.returncode, json.loads(out.stdout) if out.stdout else {}

    def outcomes(self, result) -> dict[str, str]:
        return {c["path"]: c["outcome"] for c in result["evidence"]["comparisons"]}


class AdapterTests(EvidenceCase):
    def test_phases_and_nothing_personal(self):
        self.write({"CLAUDE.md": "@docs/a.md\n", "docs/a.md": "@b.md\n", "docs/b.md": "b\n", "db/CLAUDE.md": "@x.md\n", "db/x.md": "x\n"})
        made = self.make(
            self.record("docs/b.md", "include", parent_file_path=str(self.root / "docs/a.md")),  # arrives before its parent
            self.record("docs/a.md", "include", parent_file_path=str(self.root / "CLAUDE.md")),
            self.record("CLAUDE.md", prompt=SECRET, globs=[SECRET]),
            self.record("db/x.md", "include", parent_file_path=str(self.root / "db/CLAUDE.md")),
            self.record("db/CLAUDE.md", "nested_traversal", trigger_file_path=f"/x/{SECRET}"),
            self.record("CLAUDE.md", "compact"),
            {**self.record("x"), "file_path": f"/Users/someone/{SECRET}/CLAUDE.md", "memory_type": "User"},
        )
        self.assertEqual({e["path"]: e["phase"] for e in made["instruction_events"]},
                         {"CLAUDE.md": "startup", "docs/a.md": "startup", "docs/b.md": "startup", "db/CLAUDE.md": "on_demand", "db/x.md": "on_demand"})
        text = json.dumps(made)
        for private in (SECRET, "someone", str(self.root), "s1", "session"):
            self.assertNotIn(private, text)
        self.assertEqual(made["agent"], {"id": "claude", "version": "2.1.350"})

    def test_last_main_session_only(self):
        self.write({"CLAUDE.md": "c\n", "old.md": "o\n", "svc/CLAUDE.md": "s\n"})
        made = self.make(self.record("old.md", session="s0"), self.record("CLAUDE.md", session="s1", cwd="svc"), self.record("old.md", session="s1", agent_id="sub"))
        self.assertEqual((made["scope"], [e["path"] for e in made["instruction_events"]]), ("svc", ["CLAUDE.md"]))

    def test_unusable_logs(self):
        self.write({"CLAUDE.md": "c\n"})
        elsewhere = {**self.record("CLAUDE.md"), "cwd": "/somewhere/else"}
        for text in ("", "{", "[1]", "{}", '{"a":' * 500, json.dumps(elsewhere), json.dumps({**self.record("CLAUDE.md"), "hook_event_name": "Stop"})):
            with self.subTest(text=text[:20]):
                self.log.write_text(text, encoding="utf-8")
                out = self.run_cli("evidence", "log.jsonl", "p")
                self.assertEqual((out.returncode, out.stdout), (2, ""))
                self.assertNotIn(SECRET, out.stderr)
        self.assertEqual(self.run_cli("evidence", "missing", "p").returncode, 2)
        self.assertEqual(self.run_cli("evidence", "log.jsonl", "p", "--agent-version", "new").returncode, 2)


class FormatTests(EvidenceCase):
    def test_strict_and_silent_about_values(self):
        self.write({"CLAUDE.md": "c\n"})
        good = self.make(self.record("CLAUDE.md"))
        event = good["instruction_events"][0]
        bad = [
            {**good, "schema_version": 2}, {**good, "prompt": SECRET}, {**good, "agent": {"id": SECRET}}, {**good, "agent": {"id": "claude", "token": SECRET}},
            {**good, "scope": "../x"}, {**good, "scope": f"/{SECRET}"}, {**good, "capture": {"source": SECRET, "completeness": "partial"}},
            {**good, "capture": {"source": "unknown", "completeness": "total"}}, {**good, "files": {"../a": "0" * 64}}, {**good, "files": {"a": SECRET}},
            {**good, "instruction_events": [{**event, "path": f"/{SECRET}"}]}, {**good, "instruction_events": [{**event, "phase": "later"}]},
            {**good, "instruction_events": [{**event, "transcript": SECRET}]}, {**good, "instruction_events": [event] * 2001}, {**good, "repository_revision": SECRET}, [],
        ]
        for data in bad:
            with self.subTest(data=str(data)[:60]):
                self.write({".repomoor/e.json": json.dumps(data)})
                out = self.run_cli("verify", "p", "--evidence", ".repomoor/e.json")
                self.assertEqual((out.returncode, out.stdout), (2, ""))
                self.assertNotIn(SECRET, out.stderr)
        for rel in ("../log.jsonl", "missing.json"):
            self.assertEqual(self.run_cli("verify", "p", "--evidence", rel).returncode, 2)


class ReconcileTests(EvidenceCase):
    def test_agreement_confirms_a_contract(self):
        self.write({"AGENTS.md": "a\n"})
        self.contracts(SHARED)
        self.make(self.record("AGENTS.md"))
        code, result = self.verify()
        item = result["results"][0]
        self.assertEqual((code, item["status"], item["evidence_level"], item["reason_code"]), (0, "pass", "observed", "reported"))
        self.assertEqual(self.outcomes(result), {"AGENTS.md": "agrees"})

    def test_a_missing_record_counts_only_in_a_complete_capture(self):
        self.write({"CLAUDE.md": "@AGENTS.md\n", "AGENTS.md": "a\n"})
        self.contracts({**SHARED, "path": "CLAUDE.md"}, {**SHARED, "id": "agents"})
        old = ("--agent-version", "2.1.345")
        cases = [((), "not-settled", 0), (("--agent-version", "2.1.350"), "not-settled", 0), (("--startup-complete", "--agent-version", "2.1.346"), "not-reported", 1), (("--startup-complete", *old), "not-settled", 0), (("--startup-complete",), "not-settled", 0)]
        for options, outcome, code in cases:
            with self.subTest(options=options):
                self.make(self.record("CLAUDE.md"), options=options)
                status, result = self.verify()
                self.assertEqual((self.outcomes(result), status), ({"CLAUDE.md": "agrees", "AGENTS.md": outcome}, code))
                levels = {r["contract_id"]: r["evidence_level"] for r in result["results"]}
                self.assertEqual(levels["agents"], "observed" if outcome == "not-reported" else "predicted")  # never called observed without a record

    def test_evidence_cannot_turn_a_predicted_failure_into_a_pass(self):
        self.write({"CLAUDE.md": "c\n", "AGENTS.md": "a\n"})
        self.contracts(SHARED)
        self.make(self.record("CLAUDE.md"), self.record("AGENTS.md"))
        code, result = self.verify()
        self.assertEqual((code, result["results"][0]["status"], result["results"][0]["reason_code"]), (3, "unknown", "evidence-disagrees"))
        self.assertEqual(self.outcomes(result)["AGENTS.md"], "not-predicted")

    def test_evidence_about_something_else_is_not_used(self):
        self.write({"AGENTS.md": "a\n", "svc/k": ""})
        self.contracts(SHARED)
        made = self.make(self.record("AGENTS.md"))
        cases = {"files-mismatch": (made, {"AGENTS.md": "changed\n"}, ()), "scope-mismatch": ({**made, "scope": "gone"}, {}, ()), "agent-mismatch": (made, {}, ("--agents", "codex"))}
        for problem, (data, change, options) in cases.items():
            with self.subTest(problem=problem):
                self.write({"AGENTS.md": "a\n", **change, ".repomoor/e.json": json.dumps(data)})
                code, result = self.verify(*options)
                self.assertEqual((code, result["evidence"]["used"], [p["code"] for p in result["evidence"]["problems"]]), (3, False, [problem]))
                self.assertNotIn("observed", [r["evidence_level"] for r in result["results"]])

    def test_a_new_instruction_file_makes_old_evidence_stale(self):
        self.write({"AGENTS.md": "a\n"})
        self.make(self.record("AGENTS.md"))
        self.write({"db/CLAUDE.md": "new\n"})
        self.assertFalse(self.verify()[1]["evidence"]["used"])

    def test_evidence_for_another_folder_does_not_confirm_a_contract(self):
        self.write({"AGENTS.md": "a\n", "svc/k": ""})
        self.contracts(SHARED)
        self.make(self.record("AGENTS.md", cwd="svc"))
        result = self.verify()[1]
        self.assertEqual((result["evidence"]["used"], result["results"][0]["evidence_level"]), (True, "predicted"))

    def test_synthetic_evidence_is_never_called_observed(self):
        self.write({"AGENTS.md": "a\n"})
        self.contracts(SHARED)
        made = self.make(self.record("AGENTS.md"))
        self.write({".repomoor/e.json": json.dumps({**made, "capture": {**made["capture"], "source": "synthetic"}})})
        self.assertEqual(self.verify()[1]["results"][0]["evidence_level"], "synthetic")
        self.assertIn("SYNTHETIC, not a real session", self.run_cli("verify", "p", "--evidence", ".repomoor/e.json").stdout)

    def test_without_contracts_it_still_compares(self):
        self.write({"CLAUDE.md": "c\n", "AGENTS.md": "a\n"})
        self.make(self.record("CLAUDE.md"))
        code, result = self.verify()
        self.assertEqual((code, result["status"], self.outcomes(result)), (0, "none", {"CLAUDE.md": "agrees"}))

    def test_the_library_result_matches_the_documented_outcomes(self):
        page = (BASE / "docs" / "EVIDENCE.md").read_text(encoding="utf-8")
        for name in (*evidence.OUTCOMES, *evidence.SOURCES, *evidence.PHASES, *evidence.COMPLETENESS):
            self.assertIn(f"`{name}`", page)


if __name__ == "__main__":
    unittest.main()
