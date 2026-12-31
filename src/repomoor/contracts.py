"""Instruction contracts: what a team relies on its agents receiving, written down and checked.

A contract file is plain data. It is validated completely before anything is evaluated, and any mistake
in it is an error, because a contract that is silently skipped looks exactly like one that holds.
Every result is pass, fail or unknown, and unknown is never counted as a pass.
"""
from __future__ import annotations

import re
from typing import Any

from .checks import completeness
from .fs import is_plain_relative, kind_of, read_bounded
from .loading import NAMES, Files, build_view, instruction_files, loading_state
from .parsing import parse_json

DEFAULT_PATH = ".repomoor/contracts.json"
SCHEMA_VERSION = 1
MAX_BYTES = 65_536
MAX_CONTRACTS = 200
MAX_TOKENS = 1_000_000
SEVERITIES = ("error", "warning")
# For each kind: the fields it needs, and the ones it may have. Anything else is refused.
KINDS = {
    "instruction_loaded": ({"id", "kind", "agents", "path", "required_state"}, {"scope", "severity"}),
    "file_exists": ({"id", "kind", "path"}, {"severity"}),
    "max_startup_tokens": ({"id", "kind", "agents", "maximum"}, {"scope", "severity"}),
}
# "conditional" asks that the file loads at least when it is relevant, so "always" satisfies it too.
REQUIRED = {"always": ("always",), "conditional": ("always", "conditional")}
# Stable reason codes, part of the JSON contract.
REASONS = {
    "loaded": "The file loads as required.",
    "only-when-relevant": "The file loads, but not every session as required.",
    "matches-no-file": "The file loads only for files that match its patterns, and none does.",
    "not-loaded": "The file exists, but this agent does not load it.",
    "cut-off": "The file starts to load, but its end falls beyond the agent's size limit.",
    "file-missing": "The file does not exist.",
    "file-present": "The file exists.",
    "scope-missing": "The folder the agent is started in does not exist.",
    "within-budget": "The estimated startup text is within the budget.",
    "over-budget": "The estimated startup text is over the budget.",
    "not-settled": "The files that were read do not settle it.",
    "reported": "The agent reported loading the file.",
    "not-reported": "A complete capture does not list the file, although it was predicted.",
    "evidence-disagrees": "The agent reported loading a file that should not load by the documented rules.",
}
# A budget that was already exceeded is worse when the estimate grows by this share and this many tokens.
MATERIAL_TOKENS = (0.10, 100)


class ContractError(ValueError):
    """The contract file is not usable. `problems` says what to change."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems[:3]))
        self.problems = problems


def load(root: Any, rel: str = DEFAULT_PATH) -> list[dict[str, Any]] | None:
    """The validated contracts, or None when the file does not exist."""
    if not is_plain_relative(rel):
        raise ContractError(["the contract file must be a path inside the project"])
    text, issue = read_bounded(root, rel, MAX_BYTES)
    if issue:
        raise ContractError([f"the contract file cannot be read ({issue})"])
    if text is None:
        return None
    data, issue = parse_json(text, unique_keys=True)
    if issue:
        raise ContractError([f"the contract file is not usable JSON ({issue})"])
    return validate(data)


def _show(value: Any) -> str:
    text = str(value)
    return "'" + (text if len(text) <= 60 else text[:57] + "...") + "'"


def validate(data: Any) -> list[dict[str, Any]]:
    if not isinstance(data, dict):
        raise ContractError(["the contract file must hold one JSON object"])
    problems = [f"unknown field {_show(k)}" for k in data if k not in ("schema_version", "contracts")]
    if type(data.get("schema_version")) is not int or data["schema_version"] != SCHEMA_VERSION:
        problems.append(f"schema_version must be {SCHEMA_VERSION}")
    items = data.get("contracts")
    if not isinstance(items, list):
        problems.append("contracts must be a list")
        items = []
    if len(items) > MAX_CONTRACTS:
        raise ContractError([f"there can be at most {MAX_CONTRACTS} contracts"])
    seen: set[str] = set()
    clean = []
    for number, item in enumerate(items, 1):
        label = f"contract {number}"
        if not isinstance(item, dict):
            problems.append(f"{label} must be an object")
            continue
        name = item.get("id")
        if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?", name):
            problems.append(f"{label}: id must be 1 to 64 lowercase letters, digits and hyphens")
        else:
            label += f" ({name})"
            if name in seen:
                problems.append(f"{label}: this id is used twice")
            seen.add(name)
        found = _contract_problems(item)
        problems += [f"{label}: {p}" for p in found]
        if not found and isinstance(name, str):
            clean.append(_normal(item))
    if problems:
        raise ContractError(problems)
    return clean


def _contract_problems(item: dict[str, Any]) -> list[str]:
    kind = item.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        return ["kind must be one of " + ", ".join(KINDS)]
    needed, optional = KINDS[kind]
    problems = [f"{field} is missing" for field in sorted(needed - set(item))]
    problems += [f"unknown field {_show(field)}" for field in item if field not in needed | optional]
    if "severity" in item and item["severity"] not in SEVERITIES:
        problems.append("severity must be error or warning")
    if "agents" in item and "agents" in needed:
        agents = item["agents"]
        if not isinstance(agents, list) or not agents or not all(isinstance(a, str) for a in agents):
            problems.append("agents must be a list of agent names")
        else:
            problems += [f"unknown agent {_show(a)}; known: {', '.join(NAMES)}" for a in agents if a not in NAMES]
            if len(set(agents)) != len(agents):
                problems.append("agents lists a name twice")
    if "path" in item and not (isinstance(item["path"], str) and len(item["path"]) <= 1000 and is_plain_relative(item["path"])):
        problems.append("path must be a relative path inside the project, without '..'")
    if "scope" in item and "scope" in optional:
        scope = item["scope"]
        if not (isinstance(scope, str) and (scope == "." or (len(scope) <= 1000 and is_plain_relative(scope)))):
            problems.append("scope must be \".\" or a relative folder inside the project, without '..'")
    if "required_state" in item and item["required_state"] not in tuple(REQUIRED):
        problems.append("required_state must be one of " + ", ".join(REQUIRED))
    if "maximum" in item and not (type(item["maximum"]) is int and 1 <= item["maximum"] <= MAX_TOKENS):
        problems.append(f"maximum must be a whole number from 1 to {MAX_TOKENS}")
    return problems


def _normal(item: dict[str, Any]) -> dict[str, Any]:
    out = {"severity": "error", **item}
    if "agents" in out:
        out = {"scope": ".", **out, "agents": sorted(out["agents"], key=list(NAMES).index)}
    return out


def evaluate(contracts: list[dict[str, Any]], files: Files, inventory: dict[str, Any], agents: list[str]) -> list[dict[str, Any]]:
    """One result per contract and selected agent, in the order of the file. Walks nothing: it reuses the inventory."""
    for rel in instruction_files(files):
        files.text(rel)  # so that unreadable files are known before anything is judged
    known = {"completeness": completeness(files, inventory)}
    out = []
    for item in contracts:
        if item["kind"] == "file_exists":
            out.append(_file_exists(item, files))
            continue
        start = "" if item["scope"] == "." else item["scope"]
        for agent in item["agents"]:
            if agent not in agents:
                continue
            kind = kind_of(files.root, start) if start else "folder"
            if kind != "folder":
                out.append(_result(item, agent, "fail" if kind in ("absent", "file") else "unknown", "scope-missing" if kind in ("absent", "file") else "not-settled",
                                   f"{start}/ does not exist." if kind in ("absent", "file") else f"{start}/ could not be examined.", {}, [start]))
                continue
            if start in inventory["skipped"] or any(start.startswith(s + "/") for s in inventory["skipped"]):
                out.append(_result(item, agent, "unknown", "not-settled", f"{start}/ is in a folder that is not scanned.", {}, [start]))
                continue
            view = build_view(agent, files, start)
            out.append((_loaded if item["kind"] == "instruction_loaded" else _budget)(item, agent, view, known, files))
    return out


def _result(item: dict[str, Any], agent: str, status: str, code: str, reason: str, actual: dict[str, Any], paths: list[str], evidence: str = "predicted") -> dict[str, Any]:
    assert code in REASONS, code
    expected = {"instruction_loaded": lambda: {"state": item["required_state"]}, "file_exists": lambda: {"exists": True},
                "max_startup_tokens": lambda: {"maximum_estimated_tokens": item["maximum"]}}[item["kind"]]()
    return {"contract_id": item["id"], "kind": item["kind"], "severity": item["severity"], "agent": agent, "scope": item.get("scope", ""),
            "path": item.get("path", ""), "status": status, "evidence_level": "unavailable" if status == "unknown" else evidence,
            "reason_code": code, "reason": reason, "expected": expected, "actual": actual, "affected_paths": list(dict.fromkeys(p for p in paths if p))}


def _file_exists(item: dict[str, Any], files: Files) -> dict[str, Any]:
    kind, path = kind_of(files.root, item["path"]), item["path"]
    if kind == "file":
        return _result(item, "", "pass", "file-present", f"{path} exists.", {"exists": True}, [path], "observed")
    if kind in ("outside", "unreadable"):
        return _result(item, "", "unknown", "not-settled", f"{path} " + ("is a link that leaves the project." if kind == "outside" else "could not be examined."), {}, [path])
    return _result(item, "", "fail", "file-missing", f"{path} " + ("does not exist." if kind == "absent" else "is not a file."), {"exists": False}, [path], "observed")


def _loaded(item: dict[str, Any], agent: str, view: dict[str, Any], known: dict[str, Any], files: Files) -> dict[str, Any]:
    path, name = item["path"], NAMES[agent]
    state = loading_state(known, view, path, files.present)
    if state == "absent" and kind_of(files.root, path) != "absent":
        state = "unknown"  # it is there, in a place that is not scanned
    actual: dict[str, Any] = {"state": state}
    detail = next((x for x in view["not_read"] if x["path"] == path), None)
    if state == "unknown":
        why = next((x["why"] for x in view["uncertain"] if x["path"] == path), "part of the project was not scanned or could not be read")
        return _result(item, agent, "unknown", "not-settled", f"It is not known whether {name} loads {path}: {why}.", actual, [path])
    entry = next((x for x in view["always"] if path in (x["path"], x["resolves_to"])), None)
    if entry and entry["cut_off"]:
        return _result(item, agent, "fail", "cut-off", f"{name} stops reading {path} at its size limit, so the end is lost.", {**actual, "cut_off": True}, [path])
    rule = next((x for x in view["when_relevant"] if path in (x["path"], x["resolves_to"])), None)
    if state == "conditional" and rule["matches_files"] is False:
        return _result(item, agent, "fail", "matches-no-file", f"{name} loads {path} only {rule['when']}, and no file matches.", {**actual, "matches_files": False}, [path])
    if state in REQUIRED[item["required_state"]]:
        how = "every session" if state == "always" else "when it is relevant"
        via = f", {entry['via']}" if entry and entry["via"] else ""
        return _result(item, agent, "pass", "loaded", f"{name} loads {path} {how}{via}.", actual, [path])
    if state == "conditional":
        return _result(item, agent, "fail", "only-when-relevant", f"{name} loads {path} only {rule['when']}.", actual, [path])
    if state == "absent":
        return _result(item, agent, "fail", "file-missing", f"{path} does not exist.", actual, [path])
    why = detail["why"] if detail else "nothing brings it in"
    return _result(item, agent, "fail", "not-loaded", f"{name} does not load {path}: {why}.", actual, [path, detail["cause"] if detail else ""])


def _budget(item: dict[str, Any], agent: str, view: dict[str, Any], known: dict[str, Any], files: Files) -> dict[str, Any]:
    tokens, most, name = view["estimated_tokens"], item["maximum"], NAMES[agent]
    paths = [x["path"] for x in sorted(view["always"], key=lambda x: -x["tokens"])]
    actual = {"estimated_tokens": tokens}
    if tokens > most:  # what was not seen could only add to it
        return _result(item, agent, "fail", "over-budget", f"{name} loads about {tokens:,} tokens at the start. The budget is {most:,}.", actual, paths[:10])
    if not (known["completeness"]["files_known"] and view["contents_known"] and view["folders_known"]) or any(x["at_start"] for x in view["uncertain"]):
        return _result(item, agent, "unknown", "not-settled", f"{name} loads at least about {tokens:,} tokens at the start, but not everything could be read.", actual, paths[:10])
    return _result(item, agent, "pass", "within-budget", f"{name} loads about {tokens:,} tokens at the start. The budget is {most:,}.", actual, paths[:10])


def summary(results: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {s: sum(r["status"] == s for r in results) for s in ("pass", "fail", "unknown")}
    status = "fail" if counts["fail"] else "incomplete" if counts["unknown"] else "pass" if results else "none"
    return {"status": status, "counts": counts}


def compare_contracts(baseline: list[dict[str, Any]] | None, candidate: list[dict[str, Any]] | None, before: list[dict[str, Any]],
                      after: list[dict[str, Any]], proposed: list[dict[str, Any]], problems: dict[str, list[str]]) -> dict[str, Any]:
    """The contracts from before the change are the ones enforced, so a change cannot drop or soften its own.

    `before` and `after` are results of the baseline contracts on each version. `proposed` are results of the
    candidate contracts on the new version; only added or changed ones matter there. Pure."""
    old, new = ({c["id"]: c for c in side or []} for side in (baseline, candidate))
    policy = [] if problems["after"] else _policy_changes(old, new)  # an unreadable policy is reported as such, not as a mass removal
    past = {(r["contract_id"], r["agent"]): r for r in before}
    rows = []
    for now in after:
        was = past[now["contract_id"], now["agent"]]
        rows.append({"change": _change(was, now), "policy": "baseline", "before": was["status"], "after": now["status"], "was": was["actual"], "result": now})
    touched = {p["contract_id"]: p["change"] for p in policy if p["change"] != "removed"}
    for now in proposed:
        if now["contract_id"] in touched:
            same = next((r for r in rows if (r["result"]["contract_id"], r["result"]["agent"]) == (now["contract_id"], now["agent"])), None)
            if same and same["after"] == now["status"]:
                continue  # the baseline version of this contract already says so
            rows.append({"change": {"fail": "new-failing", "unknown": "incomplete", "pass": "new-passing"}[now["status"]], "policy": "candidate",
                         "before": "", "after": now["status"], "was": {}, "result": now})
    counts = {kind: sum(r["change"] == kind for r in rows) for kind in CHANGES}
    blocking = sum(counts[k] for k in BLOCKING) + len(problems["after"][:1])
    unsettled = counts["incomplete"] or problems["before"]
    return {"status": "regressed" if blocking else "incomplete" if unsettled else "pass" if rows else "none",
            "counts": counts, "blocking": blocking, "results": rows, "policy_changes": policy,
            "problems": [{"side": side, "message": m} for side in ("before", "after") for m in problems[side]]}


CHANGES = ("stable", "regression", "worsened", "existing-failure", "resolved", "incomplete", "failing-unverified-before", "new-failing", "new-passing")
BLOCKING = ("regression", "worsened", "failing-unverified-before", "new-failing")


def _change(was: dict[str, Any], now: dict[str, Any]) -> str:
    one, two = was["status"], now["status"]
    if two == "unknown":
        return "incomplete"
    if two == "pass":
        return "resolved" if one == "fail" else "stable"
    if one == "pass":
        return "regression"
    if one == "unknown":
        return "failing-unverified-before"
    if now["kind"] == "max_startup_tokens":
        share, least = MATERIAL_TOKENS
        grown = now["actual"].get("estimated_tokens", 0) - was["actual"].get("estimated_tokens", 0)
        if grown >= max(share * was["actual"].get("estimated_tokens", 0), least):
            return "worsened"
    return "existing-failure"


def _policy_changes(old: dict[str, dict[str, Any]], new: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    out = [{"contract_id": i, "change": "added", "weaker": False, "fields": []} for i in new if i not in old]
    out += [{"contract_id": i, "change": "removed", "weaker": True, "fields": []} for i in old if i not in new]
    for name in old:
        if name in new and old[name] != new[name]:
            fields = sorted(k for k in {*old[name], *new[name]} if old[name].get(k) != new[name].get(k))
            out.append({"contract_id": name, "change": "changed", "weaker": _weaker(old[name], new[name], fields), "fields": fields})
    return sorted(out, key=lambda p: p["contract_id"])


def _weaker(old: dict[str, Any], new: dict[str, Any], fields: list[str]) -> bool:
    """True unless every changed field asks for at least as much as before."""
    stricter = {
        "severity": lambda a, b: b == "error",
        "required_state": lambda a, b: b == "always",
        "maximum": lambda a, b: b <= a,
        "agents": lambda a, b: set(a) <= set(b),
    }
    return not all(f in stricter and f in old and f in new and stricter[f](old[f], new[f]) for f in fields)
