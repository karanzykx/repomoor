#!/usr/bin/env python3
"""Command line entry point (stdlib only).

    repomoor [PATH]            what each AI coding agent reads here, and what is broken
    repomoor verify [PATH]     check the instruction contracts a project declares
    repomoor coverage [PATH]   what loads in each folder that has instructions
    repomoor compare A [B]     what changed between two copies of a project
    repomoor evidence LOG      turn a Claude Code hook log into an evidence file for verify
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
from .checks import FINDING_CODES, check, completeness
from .compare import compare
from .contracts import DEFAULT_PATH, ContractError, BLOCKING, compare_contracts, evaluate, load, summary
from .constants import OUTPUT_DIR, VERSION
from .coverage import coverage, reach
from .doctor import check_project
from .evidence import EvidenceError, apply as apply_evidence, from_claude_hook, load as load_evidence, parse_version, read_raw, reconcile
from .fs import MAX_MANIFEST_BYTES, is_local_regular_file, local_exists, read_bounded, safe_create, safe_read
from .inventory import take_inventory
from .loading import NAMES, VERIFIED, Files, instruction_files
from .output import ci_report, compare_report, contract_findings, coverage_report, github_annotations, text_report, verify_report
from .parsing import MAX_JSON_DEPTH, parse_json
from .questions import (ANSWERS_VERSION_KEY, MAX_ANSWERS_BYTES, QUESTIONS, AnswersError,
                        answers_from_user, choose, load_answers_file)
from .recommender import REASON_CODES, complexity_evidence, make_recommendations
from .report import artifact_candidates, context_markdown, evidence_text, rec_markdown
from .starter import draft
from .scanner import (MAX_DIR_ENTRIES, MAX_DIRS_DEFAULT, AGENT_PATHS, INSTRUCTION_PATHS, NESTED_RULE_NAMES, EXISTING_GRAPH_KEYWORDS, MANIFEST_NAMES, OUTPUT_KEYWORDS,
                      REPO_CONFIG_PATHS, SKIP_DIRS, SOURCE_EXTS, contains_keyword_in_config,
                      enumerate_repo, project_signals)


EXIT_FAILED, EXIT_USAGE, EXIT_INCOMPLETE, EXIT_NOTHING = 1, 2, 3, 4
ADVISOR_FLAGS = {"--catalog", "--doctor", "--apply", "--integrate", "--non-interactive", "--answers", "--max-files", "--max-depth", "--max-dirs"}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):  # a file name the console cannot show must not crash the run
        sys.stdout.reconfigure(errors="backslashreplace")
    if argv[:1] == ["advise"]:
        return advise_main(argv[1:])
    if argv[:1] == ["compare"]:
        return compare_main(argv[1:])
    if argv[:1] == ["coverage"]:
        return coverage_main(argv[1:])
    if argv[:1] == ["evidence"]:
        return evidence_main(argv[1:])
    if argv[:1] == ["verify"]:
        return verify_main(argv[1:])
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
    files = [Files(root, inv) for root, inv in zip((before, after), inventories)]
    results = [check(root, inv, _start(parser, root, args.start, must_exist=root == after), agents, args.agents is not None, read)
               for root, inv, read in zip((before, after), inventories, files)]
    contracts, declared = _compared_contracts(files, inventories, agents)
    result = compare(*results, *(read.present for read in files), contracts)
    result["reach"] = reach(*files, contracts, declared, agents)
    if args.json:
        print(json.dumps({"schema_version": 1, "repomoor": VERSION, "rules_verified": VERIFIED, **result}, indent=2, ensure_ascii=True))
    elif args.github or args.ci:
        broken = result["contracts"] or {"results": [], "problems": []}
        contracts = contract_findings([row["result"] for row in broken["results"] if row["change"] in BLOCKING + ("incomplete",)], files[1].present, DEFAULT_PATH)
        contracts += [{"level": "error" if p["side"] == "after" else "warning", "code": "contract file", "path": DEFAULT_PATH, "line": 0, "message": p["message"], "fix": ""}
                      for p in broken["problems"]]
        worse = [c["finding"] for c in result["changed"] if c["change"] in ("worsened", "severity-raised")]
        lines = github_annotations({"findings": contracts + result["new"] + worse}, _checkout_prefix(after))
        if args.ci:
            print(ci_report(compare_report(result), lines, args.ci))
        elif lines:
            print(lines)
    else:
        print(compare_report(result))
    if not args.strict:
        return 0
    # Contracts are how a team says what has to be verified, so not being able to is a failure for them alone.
    unsettled = result["contracts"] and result["contracts"]["status"] == "incomplete"
    return EXIT_FAILED if result["status"] == "regressed" else EXIT_INCOMPLETE if unsettled else 0


def _compared_contracts(files: list[Files], inventories: tuple, agents: list[str]) -> tuple[dict | None, list[dict]]:
    """(comparison, every contract declared on either side)"""
    sides: list[list[dict] | None] = []
    problems: dict[str, list[str]] = {"before": [], "after": []}
    for name, read in zip(problems, files):
        try:
            sides.append(load(read.root))
        except ContractError as exc:
            sides.append(None)
            problems[name] = exc.problems
    baseline, candidate = sides
    if baseline is None and candidate is None and not any(problems.values()):
        return None, []
    before, after = (evaluate(baseline or [], read, inv, agents) for read, inv in zip(files, inventories))
    return compare_contracts(baseline, candidate, before, after, evaluate(candidate or [], files[1], inventories[1], agents), problems), [*(baseline or []), *(candidate or [])]


def coverage_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repomoor coverage", description="Show what each agent loads at the start in every folder that has its own instructions or a contract. Read-only; no agent is run.")
    parser.add_argument("root", nargs="?", default=".", metavar="PATH", help="project folder (default: current folder)")
    parser.add_argument("--agents", metavar="LIST", help="only these agents, comma separated: " + ", ".join(NAMES))
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    root, agents = _project(parser, args.root), _agents(parser, args.agents)
    try:
        contracts = load(root) or []
    except ContractError as exc:
        return _unusable(exc)
    inventory = take_inventory(root)
    files = Files(root, inventory)
    results = evaluate(contracts, files, inventory, agents)
    known = {"completeness": completeness(files, inventory)}
    result = {"schema_version": 1, "repomoor": VERSION, "rules_verified": VERIFIED, "name": root.name or str(root),
              **coverage(files, known, contracts, results, agents), "results": results, **known}
    print(json.dumps(result, indent=2, ensure_ascii=True) if args.json else coverage_report(result))
    return 0


def verify_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repomoor verify", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Check the instruction contracts a project declares: which files each agent must receive, which files\n"
                    "must exist, and how much text may load at the start. Read-only; no agent is run.",
        epilog="exit status:\n  0  every contract holds, or --strict was not given\n  1  a contract failed (with --strict)\n"
               "  2  wrong usage, or the contract file is not usable\n  3  something could not be verified (with --strict)\n"
               "  4  there was nothing to verify (with --strict)\n\nThe format is described in docs/CONTRACTS.md.")
    parser.add_argument("root", nargs="?", default=".", metavar="PATH", help="project folder (default: current folder)")
    parser.add_argument("--contracts", metavar="FILE", help=f"contract file inside the project (default: {DEFAULT_PATH})")
    parser.add_argument("--agents", metavar="LIST", help="only these agents, comma separated: " + ", ".join(NAMES))
    parser.add_argument("--evidence", metavar="FILE", help="evidence file inside the project, made with repomoor evidence")
    parser.add_argument("--strict", action="store_true", help="use the exit status to report failed, incomplete or missing verification")
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    args = parser.parse_args(argv)
    root, agents = _project(parser, args.root), _agents(parser, args.agents)
    try:
        contracts = load(root, args.contracts or DEFAULT_PATH)
    except ContractError as exc:
        return _unusable(exc)
    if contracts is None and args.contracts:
        return _unusable(ContractError(["the contract file does not exist"]))
    inventory = take_inventory(root)
    files = Files(root, inventory)
    results = evaluate(contracts or [], files, inventory, agents)
    seen = None
    if args.evidence:
        try:
            seen = reconcile(load_evidence(root, args.evidence), files, {"completeness": completeness(files, inventory)}, agents)
        except EvidenceError as exc:
            print(f"repomoor: {exc}. Nothing was verified.", file=sys.stderr)
            return EXIT_USAGE
        results = apply_evidence(seen, results, files)
    skipped = sum(len(set(c.get("agents", ())) - set(agents)) for c in contracts or [])
    message = (f"No contracts are configured. Declare them in {DEFAULT_PATH}." if contracts is None else "The contract file lists no contracts." if not contracts
               else "None of the contracts is about the agents given with --agents.")
    result = {"schema_version": 1, "repomoor": VERSION, "rules_verified": VERIFIED, "name": root.name or str(root), **summary(results),
              "message": message if not results else "", "skipped": skipped, "results": results, "evidence": seen, "completeness": completeness(files, inventory)}
    print(json.dumps(result, indent=2, ensure_ascii=True) if args.json else verify_report(result))
    code = {"pass": 0, "fail": EXIT_FAILED, "incomplete": EXIT_INCOMPLETE, "none": EXIT_NOTHING}[result["status"]]
    if seen and code != EXIT_FAILED:
        surprises = any(c["outcome"] in ("not-predicted", "not-reported") for c in seen["comparisons"])
        code = EXIT_INCOMPLETE if surprises or not seen["used"] else 0 if code == EXIT_NOTHING else code
    return code if args.strict else 0


def evidence_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repomoor evidence", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Turn a log of Claude Code's InstructionsLoaded hook into an evidence file. Prints it; writes nothing.\n"
                    "Only project-relative paths, hashes of instruction files and the time of loading are kept.",
        epilog="docs/EVIDENCE.md shows how to record the log.")
    parser.add_argument("log", metavar="LOG", help="file the hook wrote its records to")
    parser.add_argument("root", nargs="?", default=".", metavar="PATH", help="project folder the session ran in (default: current folder)")
    parser.add_argument("--agent-version", default="", metavar="TEXT", help='for example "$(claude --version)"')
    parser.add_argument("--revision", default="", metavar="COMMIT", help="commit the session ran on, for the record; not checked")
    parser.add_argument("--startup-complete", action="store_true", help="the log holds every file loaded at the start of the last session")
    args = parser.parse_args(argv)
    root = _project(parser, args.root)
    if args.agent_version and parse_version(args.agent_version) is None:
        parser.error("--agent-version must contain a version such as 2.1.346")
    try:
        made, left = from_claude_hook(read_raw(Path(args.log).expanduser()), Path(args.root).expanduser(), Files(root, take_inventory(root)),
                                                    args.agent_version, args.startup_complete, args.revision)
    except EvidenceError as exc:
        print(f"repomoor: {exc}.", file=sys.stderr)
        return EXIT_USAGE
    print(json.dumps(made, indent=2, ensure_ascii=True))
    if any(left.values()):
        print("repomoor: left out: " + ", ".join(f"{n} {name.replace('_', ' ')}" for name, n in left.items() if n), file=sys.stderr)
    return 0


def _unusable(exc: ContractError) -> int:
    for problem in exc.problems[:20]:
        print("repomoor: contract file: " + "".join(ch if ch.isprintable() else "?" for ch in problem), file=sys.stderr)
    print("repomoor: nothing was verified.", file=sys.stderr)
    return EXIT_USAGE


def check_main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="repomoor", formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Show which instruction files each AI coding agent reads in a project, and find the ones that\n"
                    "are ignored, broken or out of date. Read-only, offline, no installs.",
        epilog="other commands:\n  repomoor verify [PATH]    check the contracts in .repomoor/contracts.json\n  repomoor coverage [PATH]  what loads in each folder, for monorepos\n  repomoor compare BEFORE [AFTER]  what a change does to agent instructions\n  repomoor starter [PATH]   draft a short AGENTS.md from commands the project defines\n"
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
    inventory = take_inventory(root)
    files = Files(root, inventory)
    result = check(root, inventory, start, agents, args.agents is not None, files)
    result = {"schema_version": 1, "repomoor": VERSION, "rules_verified": VERIFIED, "name": root.name or str(root),
              "root": str(root), "given": args.root, "start": start, **result}
    if args.json:
        del result["given"]
        print(json.dumps(result, indent=2, ensure_ascii=True))
    elif args.github or args.ci:
        lines = github_annotations(result, _checkout_prefix(root))
        if args.ci:
            return _check_in_ci(result, files, inventory, agents, lines, args)
        elif lines:
            print(lines)
    else:
        print(text_report(result, args.verbose))
    return 1 if args.strict and (result["counts"]["error"] or result["counts"]["warning"]) else 0


def _check_in_ci(result: dict, files: Files, inventory: dict, agents: list[str], lines: str, args: argparse.Namespace) -> int:
    """The GitHub Action without a version to compare with: the findings and the contracts, from one run."""
    text, failed = text_report(result), bool(result["counts"]["error"] or result["counts"]["warning"])
    try:
        contracts = load(files.root)
    except ContractError as exc:
        text += "\n\nThe contract file is not usable: " + "; ".join("".join(ch if ch.isprintable() else "?" for ch in p) for p in exc.problems[:20])
        print(ci_report(text, "\n".join(x for x in (lines, "::error title=RepoMoor contract file::The contract file is not usable, see the report.") if x), args.ci))
        return EXIT_USAGE if args.strict else 0
    code = EXIT_FAILED if failed else 0
    if contracts:
        checked = evaluate(contracts, files, inventory, agents)
        verdict = {"name": result["name"], **summary(checked), "results": checked, "skipped": 0, "message": "None of the contracts is about the agents given."}
        text += "\n\n" + verify_report(verdict)
        more = github_annotations({"findings": contract_findings(checked, files.present, DEFAULT_PATH)}, _checkout_prefix(files.root))
        lines = "\n".join(x for x in (lines, more) if x)
        code = code or {"fail": EXIT_FAILED, "incomplete": EXIT_INCOMPLETE}.get(verdict["status"], 0)
    print(ci_report(text, lines, args.ci))
    return code if args.strict else 0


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
