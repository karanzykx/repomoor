#!/usr/bin/env python3
"""Command line entry point (stdlib only).

    repomoor [PATH]            what each AI coding agent reads here, and what is broken
    repomoor compare A [B]     what changed between two copies of a project
    repomoor starter [PATH]    draft a short AGENTS.md from verified commands
    repomoor advise [PATH]     the v0.1 questionnaire about extra tools

Never follows project symlinks; never installs/executes third-party software;
never changes an existing file. Discovery uses names and bounded local manifests.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

# Re-exported so `from repomoor import cli; cli.<name>` keeps working for v0.2 callers and tests.
from .catalog import load_catalog
from .checks import FINDING_CODES, check
from .compare import compare
from .constants import OUTPUT_DIR, VERSION
from .doctor import check_project
from .fs import MAX_MANIFEST_BYTES, is_local_regular_file, local_exists, read_bounded, safe_create, safe_read
from .inventory import take_inventory
from .loading import NAMES, VERIFIED, Files, instruction_files
from .output import ci_report, compare_report, github_annotations, text_report
from .parsing import MAX_JSON_DEPTH, parse_json
from .questions import (ANSWERS_VERSION_KEY, MAX_ANSWERS_BYTES, QUESTIONS, AnswersError,
                        answers_from_user, choose, load_answers_file)
from .recommender import REASON_CODES, complexity_evidence, make_recommendations
from .report import artifact_candidates, context_markdown, evidence_text, rec_markdown
from .starter import draft
from .scanner import (MAX_DIR_ENTRIES, MAX_DIRS_DEFAULT, AGENT_PATHS, INSTRUCTION_PATHS, NESTED_RULE_NAMES, EXISTING_GRAPH_KEYWORDS, MANIFEST_NAMES, OUTPUT_KEYWORDS,
                      REPO_CONFIG_PATHS, SKIP_DIRS, SOURCE_EXTS, contains_keyword_in_config,
                      enumerate_repo, project_signals)


ADVISOR_FLAGS = {"--catalog", "--doctor", "--apply", "--integrate", "--non-interactive", "--answers", "--max-files", "--max-depth", "--max-dirs"}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):  # a file name the console cannot show must not crash the run
        sys.stdout.reconfigure(errors="backslashreplace")
    if argv[:1] == ["advise"]:
        return advise_main(argv[1:])
    if argv[:1] == ["compare"]:
        return compare_main(argv[1:])
    if argv[:1] == ["starter"]:
        return starter_main(argv[1:])
    if any(a.split("=")[0] in ADVISOR_FLAGS for a in argv):  # v0.1 command lines keep working
        return advise_main(argv)
    return check_main(argv[1:] if argv[:1] == ["check"] else argv)


def _project(parser: argparse.ArgumentParser, given: str) -> Path:
    root = Path(given).expanduser().resolve()
    if not root.is_dir():
        parser.error("Project path does not exist or is not a directory")
    return root


def _token(value: str) -> str:
    """For the GitHub Action: one run prints the report and the annotations, kept apart by this random word."""
    if not (16 <= len(value) <= 64 and value.isascii() and value.isalnum()):
        raise argparse.ArgumentTypeError("must be 16 to 64 letters and digits")
    return value


def _agents(parser: argparse.ArgumentParser, given: str | None) -> list[str]:
    if given is None:
        return list(NAMES)
    agents = list(dict.fromkeys(a.strip().lower() for a in given.split(",") if a.strip()))
    if not agents or set(agents) - set(NAMES):
        parser.error("--agents must be a comma separated list of: " + ", ".join(NAMES))
    return agents


def _start(parser: argparse.ArgumentParser, root: Path, given: str, must_exist: bool = True) -> str:
    if not given:
        return ""
    try:
        start = (root / given).resolve().relative_to(root).as_posix()
    except ValueError:
        parser.error("--from must be a folder inside the project")
    if must_exist and not (root / start).is_dir():
        parser.error("--from must be a folder inside the project")
    return "" if start == "." else start


def _checkout_prefix(root: Path) -> str:
    """Annotations need paths relative to the repository checkout, not to PATH."""
    try:
        prefix = root.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return ""
    return "" if prefix == "." else prefix + "/"


def compare_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repomoor compare", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Compare two copies of a project: which agents gain or lose instructions, and which problems are new.",
        epilog="example, for the current branch against main:\n"
               "  git worktree add --detach /tmp/before main\n  repomoor compare /tmp/before .\n  git worktree remove /tmp/before")
    parser.add_argument("before", metavar="BEFORE", help="project folder before the change")
    parser.add_argument("after", metavar="AFTER", nargs="?", default=".", help="project folder after the change (default: current folder)")
    parser.add_argument("--agents", metavar="LIST", help="only these agents, comma separated: " + ", ".join(NAMES))
    parser.add_argument("--from", dest="start", default="", metavar="DIR", help="subfolder the agent is started in")
    parser.add_argument("--strict", action="store_true", help="exit with status 1 if the change adds errors or warnings")
    form = parser.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="print the result as JSON")
    form.add_argument("--github", action="store_true", help="print GitHub Actions annotations")
    form.add_argument("--ci", metavar="TOKEN", type=_token, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    agents = _agents(parser, args.agents)
    before, after = _project(parser, args.before), _project(parser, args.after)
    inventories = take_inventory(before), take_inventory(after)
    results = [check(root, inv, _start(parser, root, args.start, must_exist=root == after), agents, args.agents is not None)
               for root, inv in zip((before, after), inventories)]
    result = compare(*results, *(set(inv["files"]) for inv in inventories))
    if args.json:
        print(json.dumps({"schema_version": 1, "repomoor": VERSION, "rules_verified": VERIFIED, **result}, indent=2, ensure_ascii=True))
    elif args.github or args.ci:
        worse = [c["finding"] for c in result["changed"] if c["change"] in ("worsened", "severity-raised")]
        lines = github_annotations({"findings": result["new"] + worse}, _checkout_prefix(after))
        if args.ci:
            print(ci_report(compare_report(result), lines, args.ci))
        elif lines:
            print(lines)
    else:
        print(compare_report(result))
    return 1 if args.strict and result["status"] == "regressed" else 0


def check_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repomoor", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Show which instruction files each AI coding agent reads in a project, and find the ones that\n"
                    "are ignored, broken or out of date. Read-only, offline, no installs.",
        epilog="other commands:\n  repomoor compare BEFORE [AFTER]  what a change does to agent instructions\n  repomoor starter [PATH]   draft a short AGENTS.md from commands the project defines\n"
               "  repomoor advise [PATH]    questionnaire about optional extra tools (see advise --help)\n\n"
               f"Loading rules were last checked against the vendors' documentation on {VERIFIED}.")
    parser.add_argument("root", nargs="?", default=".", metavar="PATH", help="project folder (default: current folder)")
    parser.add_argument("--agents", metavar="LIST", help="only these agents, comma separated: " + ", ".join(NAMES))
    parser.add_argument("--from", dest="start", default="", metavar="DIR", help="subfolder the agent is started in, for monorepos (default: the project root)")
    parser.add_argument("--strict", action="store_true", help="exit with status 1 if there are errors or warnings (for CI)")
    form = parser.add_mutually_exclusive_group()
    form.add_argument("--json", action="store_true", help="print the full result as JSON")
    form.add_argument("--github", action="store_true", help="print GitHub Actions annotations")
    form.add_argument("--verbose", action="store_true", help="list every file and note")
    form.add_argument("--ci", metavar="TOKEN", type=_token, help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    root = _project(parser, args.root)
    agents = _agents(parser, args.agents)
    start = _start(parser, root, args.start)
    result = check(root, take_inventory(root), start, agents, args.agents is not None)
    result = {"schema_version": 1, "repomoor": VERSION, "rules_verified": VERIFIED, "name": root.name or str(root),
              "root": str(root), "given": args.root, "start": start, **result}
    if args.json:
        del result["given"]
        print(json.dumps(result, indent=2, ensure_ascii=True))
    elif args.github or args.ci:
        lines = github_annotations(result, _checkout_prefix(root))
        if args.ci:
            print(ci_report(text_report(result), lines, args.ci))
        elif lines:
            print(lines)
    else:
        print(text_report(result, args.verbose))
    return 1 if args.strict and (result["counts"]["error"] or result["counts"]["warning"]) else 0


def starter_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="repomoor starter", description="Draft a short AGENTS.md from commands the project defines. Prints it; nothing is written without --write.")
    parser.add_argument("root", nargs="?", default=".", metavar="PATH", help="project folder (default: current folder)")
    parser.add_argument("--write", action="store_true", help="create AGENTS.md, only if the project has no agent instructions yet")
    args = parser.parse_args(argv)
    root = _project(parser, args.root)
    inventory = take_inventory(root)
    files = Files(root, inventory)
    text = draft(files, root.name or "Project")["text"]
    if not args.write:
        print(text, end="")
        return 0
    existing = instruction_files(files)
    if existing or inventory["truncated"]:
        why = "agent instructions already exist (" + ", ".join(existing[:5]) + ")" if existing else "the project is too large to rule out existing instructions"
        print(f"Nothing written: {why}. Run without --write to see the draft.", file=sys.stderr)
        return 1
    status = safe_create(root, "AGENTS.md", text)
    print("AGENTS.md:", status)
    return 1 if status.startswith(("ERROR", "REFUSED")) else 0


def advise_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="repomoor advise", description="Project-only AI coding tool advisor. No installs; no overwrites; stdlib-only.")
    parser.add_argument("root", nargs="?", default=".", help="Project directory (default: current directory)")
    parser.add_argument("--catalog", action="store_true", help="List informational tool catalog without reading a project")
    parser.add_argument("--doctor", action="store_true", help="Inspect project-local configuration and saved profile without writing")
    parser.add_argument("--apply", action="store_true", help=f"Create new {OUTPUT_DIR}/ report files; existing files are preserved")
    parser.add_argument("--integrate", action="store_true", help="With --apply, create minimal root agent instructions ONLY if no existing rules")
    parser.add_argument("--non-interactive", action="store_true", help="Use conservative defaults for unanswered questions")
    parser.add_argument("--answers", metavar="FILE", help="Read questionnaire answers from a small JSON file (strictly validated; read-only)")
    parser.add_argument("--json", action="store_true", help="Print preview as JSON (implies non-interactive; no writes unless --apply)")
    parser.add_argument("--max-files", type=int, default=12000, help="Maximum number of files to inspect (default: 12000)")
    parser.add_argument("--max-depth", type=int, default=6, help="Maximum directory depth (default: 6)")
    parser.add_argument("--max-dirs", type=int, default=MAX_DIRS_DEFAULT, help=f"Maximum number of directories to visit (default: {MAX_DIRS_DEFAULT})")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    if args.catalog:
        if args.apply or args.integrate or args.doctor:
            parser.error("--catalog cannot be combined with --apply, --integrate, or --doctor")
        info = load_catalog()
        if args.json:
            print(json.dumps(info, indent=2, ensure_ascii=False))
        else:
            print("RepoMoor research catalog (not a tool installer)")
            for item in info["tools"]:
                print(f"  {item['name']:<24} {item['category']:<20} {item['url']}")
            print("\nVerify current licensing, maintenance, and project-only install behavior upstream.")
        return 0
    if args.doctor and (args.apply or args.integrate):
        parser.error("--doctor is read-only and cannot be combined with --apply or --integrate")
    if args.integrate and not args.apply:
        parser.error("--integrate requires --apply")
    if args.max_files < 100 or args.max_depth < 0 or args.max_depth > 15:
        parser.error("--max-files must be at least 100 and --max-depth must be 0..15")
    if not 1 <= args.max_dirs <= 200_000:
        parser.error("--max-dirs must be 1..200000")
    root = Path(args.root).expanduser().resolve()
    if not root.is_dir():
        parser.error("Project path does not exist or is not a directory")
    preset: dict[str, str] | None = None
    if args.answers is not None:
        if args.doctor:
            parser.error("--answers cannot be combined with --doctor")
        try:
            preset = load_answers_file(Path(args.answers).expanduser())
        except AnswersError as exc:
            parser.error(f"--answers: {exc}. No files changed.")
    scan = enumerate_repo(root, args.max_files, args.max_depth, args.max_dirs)
    signals = project_signals(root, scan)
    if args.doctor:
        report = check_project(root, scan, signals)
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        else:
            print("RepoMoor project health check (read-only)")
            for item in report["checks"]:
                print(f"  [{item['level'].upper():4}] {item['message']}")
            print(f"Warnings: {report['warning_count']}. No files changed.")
        return 0
    interactive = (not args.non_interactive and not args.json and sys.stdin.isatty())
    if not interactive and not args.json and not args.non_interactive and preset is None:
        print("No interactive terminal detected: using conservative defaults. Run in a terminal for questions.")
    answers, answer_sources = answers_from_user(signals, scan, interactive, preset, quiet=args.json)
    plan = make_recommendations(scan, signals, answers)
    artifacts, notices = artifact_candidates(root, scan, signals, answers, plan, args.integrate)
    report = {"root": str(root), "scan": scan, "signals": signals, "answers": answers, "answer_sources": answer_sources, "plan": plan, "files_to_create_if_applied": list(artifacts), "notices": notices}
    if not args.json:
        print("\n=== Recommendation preview ===")
        print("Project:", root)
        print("Sampled source files:", scan["sampled_source_files"], f"(truncated: {', '.join(scan['truncation_reasons'])})" if scan["scan_truncated"] else "")
        if signals["parse_issues"]:
            print("Skipped or unparsable files:", ", ".join(f"{x['path']} ({x['code']})" for x in signals["parse_issues"]))
        print("Architecture:", plan["complexity_assessment"], "(" + ("; ".join(plan["complexity_evidence"]) or "no complexity trigger matched") + ")")
        if signals["configured_graph_tools"]:
            print("Detected graph integration(s):", ", ".join(signals["configured_graph_tools"]))
        if signals["configured_output_tools"]:
            print("Detected output tool(s):", ", ".join(signals["configured_output_tools"]))
        print("\nFoundation / pilots:")
        for x in plan["recommended"]:
            print("  +", x["name"], f"[{x['code']}]")
            print("    ", x["reason"])
            print("     evidence:", "; ".join(x["evidence"]))
        print("\nOptional:")
        for x in plan["optional_pilots"]:
            print("  ?", x["name"], f"[{x['code']}]:", x["reason"])
            print("     evidence:", "; ".join(x["evidence"]))
        print("\nIntentionally skipped:")
        for item in plan["skipped_details"]:
            print("  -", f"[{item['code']}]", item["reason"])
        for n in notices:
            print("\nNOTICE:", n)
        print("\nPlanned report files:")
        for rel in artifacts:
            print("  ", rel, "(already exists)" if local_exists(root, rel) else "(new)")
    if args.apply:
        if not args.json:
            print("\n=== Apply: create-new-files only ===")
        result: dict[str, str] = {}
        for rel, contents in artifacts.items():
            result[rel] = safe_create(root, rel, contents)
            if not args.json:
                print(" ", rel, ":", result[rel])
        report["apply_results"] = result
        if any(status.startswith("ERROR") or status.startswith("REFUSED") for status in result.values()):
            if args.json:
                print(json.dumps(report, indent=2, ensure_ascii=False))
            return 1
    elif not args.json:
        print("\nPreview complete. Nothing changed. To create the report, rerun with --apply.")
        print("To also create minimal instructions only where none exist: --apply --integrate")
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
