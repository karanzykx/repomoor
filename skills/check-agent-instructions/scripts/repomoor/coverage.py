"""Which folders matter, what each agent gets in them, and what a changed instruction file reaches.

A folder counts when it is the project root, when a contract names it, or when it holds instructions of its
own. That is a statement about where instructions differ, not a claim that people start agents there.
"""
from __future__ import annotations

import posixpath
from typing import Any

from .loading import KNOWN_NAMES, NAMES, Files, build_view, expand, instruction_files, loading_state

MAX_SCOPES = 60
SETTINGS = {".codex/config.toml": "codex", ".gemini/settings.json": "gemini"}


def scopes(files: Files, contracts: list[dict[str, Any]]) -> tuple[list[str], int]:
    """(folders, how many were left out). The root and the folders of contracts always come first."""
    named = [c["scope"] for c in contracts if "scope" in c]
    own = set()
    for rel in files.named(*KNOWN_NAMES):
        home = ("/" + rel).split("/.claude/")[0].strip("/") if "/.claude/" in "/" + rel else posixpath.dirname(rel)
        if not any(part.startswith(".") for part in home.split("/")):  # for example a skill that ships its own AGENTS.md
            own.add(home)
    own.update(("/" + rel).split("/.claude/rules/")[0].strip("/") for rel in files.claude_rules)
    ordered = list(dict.fromkeys(["", *("" if s == "." else s for s in named), *sorted(own, key=lambda s: (s.count("/"), s))]))
    keep = max(MAX_SCOPES, 1 + len(set(named)))
    return ordered[:keep], max(0, len(ordered) - keep)


def coverage(files: Files, known: dict[str, Any], contracts: list[dict[str, Any]], results: list[dict[str, Any]], agents: list[str]) -> dict[str, Any]:
    folders, left_out = scopes(files, contracts)
    rows = []
    for folder in folders:
        own = [p for p in instruction_files(files) if posixpath.dirname(p) == folder and posixpath.basename(p) in KNOWN_NAMES]
        for agent in agents:
            view = build_view(agent, files, folder)
            mine = [r for r in results if r["agent"] == agent and r["scope"] == (folder or ".")]
            states = {r["status"] for r in mine}
            certain = view["folders_known"] and view["contents_known"] and not view["uncertain"] and known["completeness"]["files_known"]
            rows.append({"scope": folder or ".", "agent": agent, "startup": [x["path"] for x in view["always"]], "when_relevant": [x["path"] for x in view["when_relevant"]],
                         "own_instructions": {p: loading_state(known, view, p, files.present) for p in own}, "estimated_tokens": view["estimated_tokens"],
                         "contracts": [{"contract_id": r["contract_id"], "status": r["status"]} for r in mine],
                         "result": "fail" if "fail" in states else "unknown" if "unknown" in states else "pass" if states else "no-contract", "complete": certain})
    return {"scopes": [f or "." for f in folders], "scopes_left_out": left_out, "rows": rows}


def reach(before: Files, after: Files, contracts: dict[str, Any] | None, declared: list[dict[str, Any]], agents: list[str]) -> list[dict[str, Any]]:
    """For every instruction or settings file that changed: which agents load it, in which folders, on either side,
    and which contracts it broke. This follows loading rules only; it does not judge what the words mean."""
    changed = {}
    for rel in sorted(_texts(before) | _texts(after)):
        was, now = rel in before.present, rel in after.present
        if was != now:
            changed[rel] = "added" if now else "removed"
        elif was and before.text(rel) != after.text(rel):
            changed[rel] = "edited"
    if not changed:
        return []
    folders = list(dict.fromkeys([*scopes(before, declared)[0], *scopes(after, declared)[0]]))[:MAX_SCOPES]
    broken = [r for r in (contracts or {"results": []})["results"] if r["change"] in ("regression", "worsened", "new-failing", "failing-unverified-before")]
    out = []
    for rel, change in changed.items():
        where: dict[str, list[str]] = {}
        for agent in agents:
            for folder in folders:
                views = [build_view(agent, side, folder) for side in (before, after)]
                if rel in SETTINGS:
                    hit = SETTINGS[rel] == agent and [x["path"] for x in views[0]["always"]] != [x["path"] for x in views[1]["always"]]
                else:
                    hit = any(rel in (x["path"], x.get("resolves_to")) for v in views for group in ("always", "when_relevant") for x in v[group])
                if hit:
                    where.setdefault(agent, []).append(folder or ".")
        ids = list(dict.fromkeys(r["result"]["contract_id"] for r in broken if rel in r["result"]["affected_paths"]))
        if where or ids:
            out.append({"path": rel, "change": change, "loaded_by": [{"agent": a, "name": NAMES[a], "scopes": s} for a, s in where.items()], "broke_contracts": ids})
    return out


def _texts(files: Files) -> set[str]:
    found = set(instruction_files(files))
    for rel in list(found):
        found.update(expand(files, rel)[1:])
    return found | {s for s in SETTINGS if s in files.present}
