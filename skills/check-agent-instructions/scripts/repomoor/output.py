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
        moved = agent["lost"] or agent["removed"] or agent["gained"]
        delta = agent["tokens_after"] - agent["tokens_before"]
        if not moved and not delta:
            quiet.append(agent["name"])
            continue
        out.append(f"{agent['name']}: about {agent['tokens_before']:,} -> {agent['tokens_after']:,} tokens every session ({delta:+,})")
        out += [f"  + {p}  now loaded" for p in agent["gained"]]
        out += [f"  x {x['path']}  no longer loaded: {x['why']}" for x in agent["lost"]]
        out += [f"  - {p}  deleted" for p in agent["removed"]]
        out.append("")
    if quiet:
        out += ["No change for " + ", ".join(quiet) + ".", ""]
    if result["new"]:
        out += ["New problems", "", *_finding_lines(result["new"]), ""]
    if result["fixed"]:
        out += ["Fixed", ""] + [f"  {f['path'] + '  ' if f['path'] else ''}{f['message']}  [{f['code']}]" for f in result["fixed"]] + [""]
    counts = result["counts"]
    out.append(f"{counts['error']} new error(s), {counts['warning']} new warning(s), {counts['note']} new note(s), {len(result['fixed'])} fixed.")
    if result["scan_truncated"]:
        out.append("The project is very large and was only partly scanned, so missing-path checks were skipped.")
    return "\n".join(_clean(line) for line in "\n".join(out).split("\n"))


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
