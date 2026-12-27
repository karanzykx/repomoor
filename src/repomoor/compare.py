"""What a change does to agent instructions: two check results in, the differences out. Pure, no I/O."""
from __future__ import annotations

import re
from typing import Any

SIZED = {"over-codex-limit", "long-always-loaded"}


def _key(item: dict[str, Any]) -> tuple[str, str, str, str]:
    """Identity of a finding across versions. Line numbers may move, and so may the sizes in SIZED
    messages. Digits elsewhere are part of a name: src/v1/api.ts and src/v2/api.ts are two problems."""
    message = re.sub(r"\d[\d,]*", "#", item["message"]) if item["code"] in SIZED else item["message"]
    return item["code"], item["path"], item["agent"], message


def compare(before: dict[str, Any], after: dict[str, Any], still_there: set[str]) -> dict[str, Any]:
    """`still_there` holds the project's files after the change: dropping a file on purpose is not a regression."""
    old = {_key(f) for f in before["findings"]}
    new = {_key(f) for f in after["findings"]}
    added = [f for f in after["findings"] if _key(f) not in old]
    fixed = [f for f in before["findings"] if _key(f) not in new]
    agents = []
    for past, now in zip(before["agents"], after["agents"]):
        was, has = ([x["path"] for x in v["always"]] for v in (past, now))
        reasons = {x["path"]: x["why"] for x in now["not_read"]}
        later = {x["path"]: x["when"] for x in now["when_relevant"]}
        lost = [{"path": p, "why": reasons.get(p) or ("now loaded only " + later[p] if p in later else "it no longer loads at the start")}
                for p in was if p not in has and p in still_there]
        agents.append({"id": now["id"], "name": now["name"], "lost": lost,
                       "removed": [p for p in was if p not in has and p not in still_there],
                       "gained": [p for p in has if p not in was], "went_silent": bool(was) and not has,
                       "tokens_before": past["estimated_tokens"], "tokens_after": now["estimated_tokens"]})
    # A finding already explains most losses. Report the others, so that none passes silently.
    explained = {(f["agent"], f["code"]) for f in added}
    for agent in agents:
        hidden = {("claude", "agents-md-hidden"), ("codex", "override-hides-agents-md")} & explained
        if agent["went_silent"]:
            if not after["instruction_files"]:
                continue  # every instruction file was deleted, which is a choice and is listed as such
            added = [f for f in added if (f["agent"], f["code"]) != (agent["id"], "agent-reads-nothing")]
            added.append(_loss(agent, "", f"{agent['name']} no longer loads any instructions at the start.",
                               "Check that the remaining files are ones this agent reads"))
        elif not any(a == agent["id"] for a, _ in hidden):
            for item in agent["lost"]:
                if not item["why"].startswith("now loaded only"):
                    added.append(_loss(agent, item["path"], f"{agent['name']} no longer loads {item['path']}: {item['why']}.", ""))
    order = {"error": 0, "warning": 1, "note": 2}
    added.sort(key=lambda f: (order[f["level"]], f["path"], f["line"], f["code"]))
    return {"agents": agents, "new": added, "fixed": fixed,
            "counts": {level: sum(f["level"] == level for f in added) for level in order},
            "scan_truncated": before["scan_truncated"] or after["scan_truncated"]}


def _loss(agent: dict[str, Any], path: str, message: str, fix: str) -> dict[str, Any]:
    return {"level": "warning", "code": "instructions-lost", "path": path, "line": 0, "agent": agent["id"], "message": message, "fix": fix}
