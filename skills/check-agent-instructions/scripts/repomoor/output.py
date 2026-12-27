"""Text and GitHub-annotation rendering for the agent check. JSON is the raw result."""
from __future__ import annotations

from typing import Any

LABEL = {"error": "ERROR", "warning": "WARN", "note": "note"}


def _clean(text: str) -> str:
    """File names are untrusted: drop control characters so they cannot steer the terminal."""
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def _short(paths: list[str], limit: int = 4) -> str:
    return ", ".join(paths[:limit]) + (f" and {len(paths) - limit} more" if len(paths) > limit else "")


def text_report(result: dict[str, Any], verbose: bool = False) -> str:
    out = [f"RepoMoor: what AI coding agents read in {result['name']}" + (f" (started in {result['start']}/)" if result["start"] else ""), ""]
    if not result["instruction_files"]:
        out += ["No agent instruction files found (AGENTS.md, CLAUDE.md, .cursor/rules and so on).",
                "That is fine for a small project. To draft a short AGENTS.md from commands this",
                "project really has, run: repomoor starter " + _clean(result["given"]), ""]
        return "\n".join(out)
    hints = {f["agent"]: f for f in result["findings"] if f["code"] == "agent-reads-nothing" and f["level"] == "note"}
    for view in result["agents"]:
        always = view["always"]
        total = f"about {view['estimated_tokens']:,} tokens every session" if always else "nothing loaded at the start"
        if view["id"] in hints:
            total = "reads none of these files"
        out.append(f"{view['name']}: {total}")
        for item in always:
            via = f"  ({item['via']})" if item["via"] else ""
            out.append(f"  + {item['path']}  {item['lines']} lines{via}")
        if view["when_relevant"]:
            if verbose:
                out += [f"  ~ {x['path']}  {x['when']}" for x in view["when_relevant"]]
            else:
                out.append(f"  ~ later, when relevant: {_short([x['path'] for x in view['when_relevant']], 3)}")
        shown = view["not_read"] if verbose else view["not_read"][:3]
        out += [f"  x {x['path']}  not read: {x['why']}" for x in shown]
        if len(view["not_read"]) > len(shown):
            out.append(f"  x {len(view['not_read']) - len(shown)} more not read (--verbose lists them)")
        if view["id"] in hints:
            out.append(f"    To include it: {hints[view['id']]['fix']}")
        if verbose and view["note"]:
            out.append(f"    {view['note']}")
        out.append("")
    listed = [f for f in result["findings"] if f not in hints.values()]
    if listed:
        out += ["Findings", "", *_finding_lines(listed), ""]
    counts = result["counts"]
    out.append(f"{counts['error']} error(s), {counts['warning']} warning(s), {len([f for f in listed if f['level'] == 'note'])} note(s). Nothing was changed.")
    if result["scan_truncated"]:
        out.append("The project is very large and was only partly scanned, so missing-path checks were skipped.")
    out.append("Token counts are estimates (characters / 4) and cover this project's files only.")
    return "\n".join(_clean(line) for line in "\n".join(out).split("\n"))


def compare_report(result: dict[str, Any]) -> str:
    out = ["RepoMoor: what this change does to agent instructions", ""]
    quiet = []
    for agent in result["agents"]:
        delta = agent["tokens_after"] - agent["tokens_before"]
        if not agent["transitions"] and not delta:
            quiet.append(agent["name"])
            continue
        out.append(f"{agent['name']}: about {agent['tokens_before']:,} -> {agent['tokens_after']:,} tokens every session ({delta:+,})")
        out += [_transition(t) for t in agent["transitions"][:MAX_LISTED]]
        if len(agent["transitions"]) > MAX_LISTED:
            out.append(f"    {len(agent['transitions']) - MAX_LISTED} more (--json lists them)")
        out.append("")
    if quiet:
        out += ["No change for " + ", ".join(quiet) + ".", ""]
    if result.get("reach"):
        out += _reach(result["reach"])
    if result["contracts"]:
        out += _contract_changes(result["contracts"])
    if result["new"]:
        out += ["New problems", "", *_finding_lines(result["new"]), ""]
    for title, kinds in (("Got worse", ("worsened", "severity-raised")), ("Got better", ("improved", "severity-lowered"))):
        items = [c for c in result["changed"] if c["change"] in kinds]
        if items:
            out += [title, ""]
            for item in items:
                out += _finding_lines([item["finding"]])
                if item["before"]["measure"] and item["change"] in ("worsened", "improved"):
                    now = item["finding"]["measure"]
                    out.append(f"        Before: {item['before']['measure']['value']:,} {now['unit']}. Now: {now['value']:,}." + (f" Limit: {now['limit']:,}." if now["limit"] else ""))
            out.append("")
    if result["fixed"]:
        out += ["Fixed", ""] + [f"  {f['path'] + '  ' if f['path'] else ''}{f['message']}  [{f['code']}]" for f in result["fixed"]] + [""]
    if result["completeness"]["status"] == "partial":
        out += ["Not verified", ""]
        out += [f"  {r['side']}: {r['path'] + ': ' if r['path'] else ''}{r['message']}" for r in result["completeness"]["reasons"][:MAX_LISTED]]
        out += [f"  {u['path'] + ': ' if u['path'] else ''}{u['message']}" for u in result["unverified"][:MAX_LISTED]]
        hidden = max(0, len(result["completeness"]["reasons"]) - MAX_LISTED) + max(0, len(result["unverified"]) - MAX_LISTED)
        out += [f"  {hidden} more (--json lists them)"] * bool(hidden) + [""]
    counts = result["counts"]
    out.append(f"{counts['error']} new error(s), {counts['warning']} new warning(s), {counts['note']} new note(s), {result['existing']} unchanged, {len(result['fixed'])} fixed.")
    partly = " Some of it could not be verified, see above."
    broken = result["contracts"]["blocking"] if result["contracts"] else 0
    what = " and ".join([f"breaks {broken} contract check(s)"] * bool(broken) + [f"adds or worsens {result['regressions']} problem(s)"] * bool(result["regressions"]))
    out.append({"regressed": f"Result: this change {what}." + (partly if result["completeness"]["status"] == "partial" else ""),
                "incomplete": "Result: no new problem was found, but the comparison is incomplete.",
                "clean": "Result: this change adds no problems."}[result["status"]])
    return "\n".join(_clean(line) for line in "\n".join(out).split("\n"))


MAX_LISTED = 20


def _transition(item: dict[str, Any]) -> str:
    why = f": {item['why']}" if item["why"] else ""
    after = {"always": ("+", "now loaded every session"), "conditional": ("~", "now loaded only when relevant"), "not_loaded": ("x", "no longer loaded" + why),
             "absent": ("-", "deleted"), "unknown": ("?", "not known whether it still loads")}
    mark, text = after[item["after"]]
    if item["after"] == "conditional" and item["before"] != "always":
        text = "now loaded when relevant"
    if item["before"] in ("absent", "unknown") and item["after"] == "not_loaded":
        text = "not loaded" + why
    return f"  {mark} {item['path']}  {text}"


def _reach(items: list[dict[str, Any]]) -> list[str]:
    """Which agents load a changed file. Known from loading rules; the effect of the words is not judged."""
    out = ["Changed instructions, and who loads them", ""]
    for item in items[:MAX_LISTED]:
        out.append(f"  {item['path']} ({item['change']})")
        same: dict[tuple[str, ...], list[str]] = {}
        for entry in item["loaded_by"]:
            same.setdefault(tuple(entry["scopes"]), []).append(entry["agent"])
        for folders, agents in same.items():
            out.append(f"        {', '.join(agents)}: started in {_short(list(folders), 3)}")
        if item["broke_contracts"]:
            out.append(f"        Broken contracts: {', '.join(item['broke_contracts'])}")
    return out + [f"  {len(items) - MAX_LISTED} more (--json lists them)"] * (len(items) > MAX_LISTED) + [""]


def coverage_report(result: dict[str, Any]) -> str:
    agents = list(dict.fromkeys(r["agent"] for r in result["rows"]))
    cells = {(r["scope"], r["agent"]): (f"{r['estimated_tokens']:,}" if r["startup"] else "none") + ("" if r["complete"] else "?")
             + {"pass": " PASS", "fail": " FAIL", "unknown": " ?", "no-contract": ""}[r["result"]] for r in result["rows"]}
    first = max([len(s) for s in result["scopes"]] + [6])
    widths = {a: max([len(a)] + [len(cells[s, a]) for s in result["scopes"]]) for a in agents}
    out = [f"RepoMoor: what loads at the start, by folder and agent, in {result['name']}", "",
           "  " + "FOLDER".ljust(first) + "".join("  " + a.rjust(widths[a]) for a in agents)]
    out += ["  " + s.ljust(first) + "".join("  " + cells[s, a].rjust(widths[a]) for a in agents) for s in result["scopes"]]
    out += ["", "Numbers are estimated tokens (characters / 4). \"none\" means no instructions from this project load at the start.",
            "PASS and FAIL are about contracts for that folder; a folder without either has no contract."]
    if result["scopes_left_out"]:
        out.append(f"{result['scopes_left_out']} more folder(s) with their own instructions are not shown.")
    unread = [(r["scope"], r["agent"], p) for r in result["rows"] for p, state in r["own_instructions"].items() if state == "not_loaded"]
    if unread:
        by_file: dict[str, list[str]] = {}
        for _, agent, path in unread:
            by_file.setdefault(path, []).append(agent)
        out += ["", "Not read by an agent started in the file's own folder:"] + [f"  {p}: {', '.join(a)}" for p, a in list(by_file.items())[:MAX_LISTED]]
        if len(by_file) > MAX_LISTED:
            out.append(f"  {len(by_file) - MAX_LISTED} more (--json lists them)")
    failed = [r for r in result["results"] if r["status"] != "pass"]
    if failed:
        out += ["", "Contracts", ""] + [line for r in failed for line in _contract_lines(r, MARK[r["status"]])]
    out += ["", BASIS]
    return "\n".join(_clean(line) for line in "\n".join(out).split("\n"))


MARK = {"pass": "PASS", "fail": "FAIL", "unknown": "?"}
BASIS = "Predicted from each vendor's documented loading rules. No agent was run."


def _where(item: dict[str, Any]) -> str:
    return "  ".join(x for x in (item["contract_id"], item["agent"], item["scope"] if item["scope"] not in ("", ".") else "") if x)


def _contract_lines(item: dict[str, Any], mark: str) -> list[str]:
    level = " (warning)" if item["severity"] == "warning" and item["status"] == "fail" else ""
    return [f"  {mark:<5} {_where(item)}{level}", f"        {item['reason']}"]


def verify_report(result: dict[str, Any]) -> str:
    out = [f"RepoMoor: instruction contracts in {result['name']}", ""]
    if result["status"] == "none":
        out += [result["message"], "Nothing was verified."]
    else:
        for item in result["results"]:
            out += _contract_lines(item, MARK[item["status"]])
        counts = result["counts"]
        out += ["", f"{counts['pass']} passed, {counts['fail']} failed, {counts['unknown']} unknown." + (f" {result['skipped']} not checked because of --agents." if result["skipped"] else "")]
        out.append({"pass": "Result: every contract that was checked holds.", "fail": "Result: verification failed.",
                    "incomplete": "Result: verification is incomplete. Unknown is not a pass."}[result["status"]])
        out.append(BASIS)
    if result.get("evidence"):
        out += ["", *_evidence(result["evidence"], result["results"])]
    return "\n".join(_clean(line) for line in "\n".join(out).split("\n"))


def _evidence(item: dict[str, Any], results: list[dict[str, Any]]) -> list[str]:
    from_where = {"claude-code-hook": "recorded by Claude Code's InstructionsLoaded hook", "user-supplied": "supplied by hand or by another tool",
                  "synthetic": "SYNTHETIC, not a real session", "unknown": "of unknown origin"}[item["source"]]
    version = f" {item['agent_version']}" if item["agent_version"] else ", version not recorded"
    out = [f"Evidence: {item['agent']}{version}, started in {item['scope']}, {from_where}, " + ("complete for the start of the session" if item["completeness"] == "startup" else "partial")]
    if not item["used"]:
        return out + ["  Not used, so nothing was confirmed:"] + [f"  {p['message']}" for p in item["problems"]]
    words = {"agrees": "as predicted", "not-predicted": "loaded, but NOT predicted", "not-reported": "predicted, but NOT reported", "not-settled": "predicted, not reported; this capture cannot tell"}
    out += [f"  {c['path']}: {words[c['outcome']]}" for c in item["comparisons"][:MAX_LISTED]]
    if len(item["comparisons"]) > MAX_LISTED:
        out.append(f"  {len(item['comparisons']) - MAX_LISTED} more (--json lists them)")
    confirmed = sum(r["reason_code"] == "reported" for r in results)
    return out + [f"  {confirmed} contract check(s) confirmed by it. The others are predictions. The file is a report, not a proof."]


TITLES = {"regression": "BROKE", "worsened": "WORSE", "failing-unverified-before": "FAIL", "new-failing": "FAIL", "existing-failure": "still",
          "resolved": "FIXED", "incomplete": "?", "new-passing": "PASS"}


def _contract_changes(contracts: dict[str, Any]) -> list[str]:
    counts = contracts["counts"]
    failing = sum(counts[k] for k in ("regression", "worsened", "failing-unverified-before", "new-failing"))
    out = ["Contracts", "", f"  Stable: {counts['stable'] + counts['new-passing']}   Broken: {failing}   Fixed: {counts['resolved']}   "
           f"Already failing: {counts['existing-failure']}   Unknown: {counts['incomplete']}"]
    if any(row["change"] not in ("stable", "new-passing") for row in contracts["results"]) or contracts["problems"]:
        out.append("")
    for row in contracts["results"]:
        if row["change"] in ("stable", "new-passing"):
            continue
        item = row["result"]
        out += _contract_lines(item, TITLES[row["change"]])
        was, now = (x.get("estimated_tokens") for x in (row["was"], item["actual"]))
        if was is not None and now is not None and was != now:
            out.append(f"        Before: about {was:,}. After: about {now:,}. Budget: {item['expected']['maximum_estimated_tokens']:,} estimated tokens.")
    if contracts["status"] == "none":
        out += ["", "  None of the contracts was checked. They are empty, or not about the agents given with --agents."]
    side = {"before": "Before this change, the contract file was not usable, so it could not be enforced", "after": "The contract file in this change is not usable"}
    out += [f"  {'FAIL' if p['side'] == 'after' else '?':<5} {side[p['side']]}: {p['message']}" for p in contracts["problems"]]
    if contracts["policy_changes"]:
        out += ["", "  This change also edits the contracts. The versions from before the change were enforced:"]
        for item in contracts["policy_changes"]:
            fields = f" ({', '.join(item['fields'])})" if item["fields"] else ""
            out.append(f"    {item['contract_id']}: {item['change']}{fields}" + ("  asks for less than before" if item["weaker"] and item["change"] != "removed" else ""))
    return out + ["", "  " + BASIS, ""]


def contract_findings(items: list[dict[str, Any]], files: set[str], contract_file: str) -> list[dict[str, Any]]:
    """Failed or unknown contract results in the shape annotations need."""
    out = []
    for item in items:
        if item["status"] != "pass":
            place = next((p for p in reversed(item["affected_paths"]) if p in files), contract_file)
            out.append({"level": item["severity"] if item["status"] == "fail" else "warning", "code": "contract " + item["contract_id"], "path": place, "line": 0,
                        "message": item["reason"] + ("" if item["status"] == "fail" else " Not verified."), "fix": ""})
    return out


def ci_report(text: str, annotations: str, token: str) -> str:
    """Everything a CI log needs from one analysis. The report quotes file names and other text from the
    repository, so GitHub is told to ignore commands until it sees the token, which the caller makes up per run."""
    return "\n".join([f"::stop-commands::{token}", text, f"::{token}::"] + ([annotations] if annotations else []))


def _finding_lines(findings: list[dict[str, Any]]) -> list[str]:
    out = []
    for item in findings:
        where = item["path"] + (f":{item['line']}" if item["line"] else "")
        out.append(f"  {LABEL[item['level']]:<5} {where + '  ' if where else ''}{item['message']}  [{item['code']}]")
        if item["fix"]:
            out.append(f"        Fix: {item['fix']}")
    return out


def github_annotations(result: dict[str, Any], prefix: str = "") -> str:
    """https://docs.github.com/actions/reference/workflow-commands-for-github-actions"""
    def data(value: str) -> str:
        return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    def prop(value: str) -> str:
        return data(value).replace(":", "%3A").replace(",", "%2C")
    lines = []
    for item in result["findings"]:
        level = {"note": "notice"}.get(item["level"], item["level"])
        where = f"file={prop(prefix + item['path'])}," + (f"line={item['line']}," if item["line"] else "") if item["path"] else ""
        lines.append(f"::{level} {where}title={prop('RepoMoor ' + item['code'])}::{data(item['message'] + (' Fix: ' + item['fix'] if item['fix'] else ''))}")
    return "\n".join(lines)
