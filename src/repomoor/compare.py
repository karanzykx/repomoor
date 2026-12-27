"""What a change does to agent instructions: two check results in, the differences out. Pure, no I/O.

Nothing here reads a message. Findings are matched by `checks.identity`, agents by id, and what an
agent receives by loading state. Whatever the scans could not settle is listed as unverified.
"""
from __future__ import annotations

import posixpath
from typing import Any

from .checks import LEVELS, NEEDS_FULL_SCAN, finding, identity
from .loading import loading_state

# A finding that was already there counts as worse (or better) when its size moves by at least this
# share of the old value and at least this many units. Smaller moves are everyday edits.
MATERIAL = {"nested-agents-md-hidden": (0, 1), "over-codex-limit": (0.10, 1024), "long-always-loaded": (0.25, 50)}
# Findings that already tell the reader why AGENTS.md stopped loading.
EXPLAINS = {"agents-md-hidden", "duplicate-instructions", "override-hides-agents-md"}


def compare(before: dict[str, Any], after: dict[str, Any], files_before: set[str], files_after: set[str],
            contracts: dict[str, Any] | None = None) -> dict[str, Any]:
    """`contracts` is the result of contracts.compare_contracts, if any contracts exist."""
    new, fixed, changed, unverified, existing = _findings(before, after, files_before, files_after)
    past, now = ({a["id"]: a for a in _unique(side["agents"])} for side in (before, after))
    agents = []
    for agent_id in now:
        if agent_id in past:
            entry = _agent(past[agent_id], now[agent_id], before, after, files_before, files_after)
            agents.append(entry)
            new += _losses(entry, new, bool(after["instruction_files"]))
            unverified += [{"kind": "loading-state", "code": "", "agent": agent_id, "path": t["path"], "message":
                            f"{entry['name']}: it is not known whether {t['path']} still loads."} for t in entry["transitions"] if t["after"] == "unknown"]
    for agent_id in sorted(set(past) ^ set(now)):
        unverified.append({"kind": "agent", "code": "", "agent": agent_id, "path": "", "message": f"{agent_id} was checked in only one of the two versions."})
    silent = {a["id"] for a in agents if a["went_silent"]}
    new = [f for f in new if not (f["code"] == "agent-reads-nothing" and f["agent"] in silent)]
    new.sort(key=lambda f: (LEVELS.index(f["level"]), f["path"], f["line"], f["code"], f["subject"]))
    serious = [f for f in new if f["level"] != "note"] + [c for c in changed if c["change"] in ("worsened", "severity-raised") and c["finding"]["level"] != "note"]
    partial = [{"side": side, **reason} for side, result in (("before", before), ("after", after)) for reason in result["completeness"]["reasons"]]
    broken = contracts["status"] if contracts else "none"
    return {"status": "regressed" if serious or broken == "regressed" else "incomplete" if partial or unverified or broken == "incomplete" else "clean",
            "contracts": contracts,
            "agents": agents, "new": new, "fixed": fixed, "changed": changed, "unverified": unverified,
            "existing": existing,
            "counts": {level: sum(f["level"] == level for f in new) for level in LEVELS}, "regressions": len(serious),
            "completeness": {"status": "partial" if partial or unverified else "complete", "reasons": partial},
            "scan_truncated": before["scan_truncated"] or after["scan_truncated"]}


def _unique(agents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = [a["id"] for a in agents]
    if len(ids) != len(set(ids)):
        raise ValueError("an agent appears twice in one result")
    return agents


def _findings(before: dict[str, Any], after: dict[str, Any], files_before: set[str], files_after: set[str]) -> tuple[list, list, list, list, int]:
    old, cur = ({identity(f): f for f in side["findings"]} for side in (before, after))
    for key, was in _moved(old, cur, files_before, files_after).items():
        old[key] = old.pop(was)
    partial = not (before["completeness"]["files_known"] and after["completeness"]["files_known"])
    blind = {r["path"] for side in (before, after) for r in side["completeness"]["reasons"] if r["code"] in ("file-unreadable", "too-many-findings")}

    def settled(item: dict[str, Any]) -> bool:
        return item["code"] == "unreadable" or not (item["path"] in blind or (partial and item["code"] in NEEDS_FULL_SCAN))
    one_sided = [(f, "new") for key, f in cur.items() if key not in old] + [(f, "fixed") for key, f in old.items() if key not in cur]
    unverified = [{"kind": "finding", "code": f["code"], "agent": f["agent"], "path": f["path"], "message":
                   f"{f['message']} It is not known whether this is {side}, because one version was only partly checked."} for f, side in one_sided if not settled(f)]
    changed = []
    for key, item in cur.items():
        if key in old:
            changed += [{"change": kind, "finding": item, "before": {"level": old[key]["level"], "measure": old[key]["measure"]}} for kind in _moves(old[key], item)]
    return ([f for f, side in one_sided if side == "new" and settled(f)], [f for f, side in one_sided if side == "fixed" and settled(f)],
            changed, unverified, len(set(old) & set(cur)))


def _moved(old: dict[tuple, dict[str, Any]], cur: dict[tuple, dict[str, Any]], files_before: set[str], files_after: set[str]) -> dict[tuple, tuple]:
    """{identity now: identity before} for problems that came along when instructions moved to another file, as
    when CLAUDE.md is renamed to AGENTS.md. Only within one folder, about the same subject, and only if one of
    the two files is not in both versions; anything looser could excuse a problem that really is new."""
    pairs: dict[tuple, tuple] = {}
    for key, item in cur.items():
        if key in old or not (item["subject"] or item["code"] == "long-always-loaded"):
            continue
        for was, past in old.items():
            if (was not in cur and was not in pairs.values() and (past["code"], past["agent"], past["subject"], past["scope"]) == (item["code"], item["agent"], item["subject"], item["scope"])
                    and posixpath.dirname(past["path"]) == posixpath.dirname(item["path"]) and (past["path"] not in files_after or item["path"] not in files_before)):
                pairs[key] = was
                break
    return pairs


def _moves(old: dict[str, Any], cur: dict[str, Any]) -> list[str]:
    kinds = []
    if old["level"] != cur["level"]:
        kinds.append("severity-raised" if LEVELS.index(cur["level"]) < LEVELS.index(old["level"]) else "severity-lowered")
    if old["measure"] and cur["measure"] and cur["code"] in MATERIAL:
        share, least = MATERIAL[cur["code"]]
        # Measured against the limit too, so raising the limit alone is never "worse".
        delta = (cur["measure"]["value"] - cur["measure"]["limit"]) - (old["measure"]["value"] - old["measure"]["limit"])
        if abs(delta) >= max(share * old["measure"]["value"], least):
            kinds.append("worsened" if delta > 0 else "improved")
    return kinds


def _agent(past: dict[str, Any], now: dict[str, Any], before: dict[str, Any], after: dict[str, Any], files_before: set[str], files_after: set[str]) -> dict[str, Any]:
    # A link and its target are two names for one text; both count, so replacing a link is noticed.
    paths = dict.fromkeys(name for v in (past, now) for group in ("always", "when_relevant") for x in v[group]
                          for name in (x["path"], x.get("resolves_to", x["path"])))
    details = {x["path"]: x for x in now["not_read"]}
    transitions = []
    for path in paths:
        one, two = loading_state(before, past, path, files_before), loading_state(after, now, path, files_after)
        if one != two:
            transitions.append({"path": path, "before": one, "after": two, "why": details.get(path, {}).get("why", ""), "cause": details.get(path, {}).get("cause", "")})
    later = {x["path"]: x["when"] for x in now["when_relevant"]}
    left = [t for t in transitions if t["before"] == "always"]
    lost = [{"path": t["path"], "why": "now loaded only " + later[t["path"]] if t["after"] == "conditional" else t["why"] or "it no longer loads at the start"}
            for t in left if t["after"] in ("conditional", "not_loaded")]
    return {"id": now["id"], "name": now["name"], "transitions": transitions, "lost": lost,
            "removed": [t["path"] for t in left if t["after"] == "absent"], "gained": [t["path"] for t in transitions if t["after"] == "always"],
            "went_silent": bool(past["always"]) and not now["always"] and not any(t["after"] == "unknown" for t in transitions),
            "tokens_before": past["estimated_tokens"], "tokens_after": now["estimated_tokens"]}


def _losses(agent: dict[str, Any], new: list[dict[str, Any]], instructions_left: bool) -> list[dict[str, Any]]:
    """A finding for every file that still exists but stopped reaching the agent, one per cause.
    A loss is left out only when a new finding is already about that very file and agent."""
    explained = {(f["agent"], f["subject"]) for f in new if f["code"] in EXPLAINS}
    nested = {(f["agent"], f["path"]) for f in new if f["code"] == "nested-agents-md-hidden" and f["level"] != "note"}  # lists its files itself
    lost = [t for t in agent["transitions"] if t["before"] in ("always", "conditional") and t["after"] == "not_loaded"]
    out = []
    if agent["went_silent"] and instructions_left:  # with no instruction files left at all, removing them was a choice
        out.append(finding("warning", "instructions-lost", "", f"{agent['name']} no longer loads any instructions at the start.",
                           "Check that the remaining files are ones this agent reads", agent=agent["id"]))
        lost = [t for t in lost if t["before"] != "always"]
    causes: dict[str, list[dict[str, Any]]] = {}
    for item in lost:
        if (agent["id"], item["path"]) in explained or ((agent["id"], item["cause"]) in nested and "/" in item["path"] and item["path"].endswith("AGENTS.md")):
            continue
        causes.setdefault(item["cause"] or "path:" + item["path"], []).append(item)
    for items in causes.values():
        first, more = items[0], len(items) - 1
        by_claude_file = first["path"].endswith("AGENTS.md") and first["cause"].endswith(("CLAUDE.md", "CLAUDE.local.md"))
        out.append(finding("warning", "instructions-lost", first["path"],
                           f"{agent['name']} no longer loads {first['path']}" + (f" and {more} more" if more else "") + f": {first['why'] or 'no other file brings it in any more'}.",
                           "Add a CLAUDE.md with the line @AGENTS.md next to it" if by_claude_file else "", agent=agent["id"], subject=first["path"]))
    return out
