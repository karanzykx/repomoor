"""What an agent reported it loaded, compared with the prediction. Reads data; starts nothing.

Two steps, so that raw records never travel further than they have to:

1. `from_claude_hook` turns records of Claude Code's documented InstructionsLoaded hook into a small evidence
   file. It keeps project-relative paths and the reason for loading, and drops everything else.
   https://code.claude.com/docs/en/hooks#instructionsloaded
2. `reconcile` compares an evidence file with the prediction for the same agent, folder and files.

Evidence is a statement by whoever made the file, not a proof. A missing record means nothing unless the
capture is declared complete, and evidence about other files or another folder is not used at all.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from .fs import is_plain_relative, read_bounded
from .loading import NAMES, SETTINGS_FILES, Files, build_view, instruction_files, loading_state
from .parsing import json_depth_exceeds, parse_json

SCHEMA_VERSION = 1
MAX_BYTES = 262_144
MAX_RAW_BYTES = 5_000_000
MAX_EVENTS = 2_000
MAX_IMPORT_DEPTH = 8
SOURCES = {
    "claude-code-hook": "recorded by Claude Code's InstructionsLoaded hook",
    "user-supplied": "written by hand or by another tool",
    "synthetic": "made up for a test, not a real session",
    "unknown": "of unknown origin",
}
COMPLETENESS = ("partial", "startup")  # "startup": every file loaded at the start is listed
PHASES = ("startup", "on_demand")
OUTCOMES = {
    "agrees": "Predicted and reported.",
    "not-predicted": "Reported, although it was not predicted.",
    "not-reported": "Predicted, but missing from a capture that is declared complete.",
    "not-settled": "Predicted and not reported, which proves nothing for this capture.",
}
# Claude Code reports AGENTS.md through this hook only from this version on.
CLAUDE_REPORTS_AGENTS_MD = (2, 1, 346)
_STARTUP_REASONS = {"session_start": "startup", "nested_traversal": "on_demand", "path_glob_match": "on_demand"}


class EvidenceError(ValueError):
    """Messages name fields and rules, never values: a rejected file may hold private text."""


def fingerprint(files: Files) -> dict[str, str]:
    """A hash for each file that decides what loads, so evidence can be tied to exactly these files."""
    found = {}
    for rel in [*instruction_files(files), *(s for s in SETTINGS_FILES if s in files.present)]:
        text = files.text(rel)
        found[rel] = "unreadable" if rel in files.issues else hashlib.sha256(text.encode("utf-8")).hexdigest()
    return found


def load(root: Path, rel: str) -> dict[str, Any]:
    if not is_plain_relative(rel):
        raise EvidenceError("the evidence file must be a path inside the project")
    text, issue = read_bounded(root, rel, MAX_BYTES)
    if text is None:
        raise EvidenceError(f"the evidence file cannot be read ({issue})" if issue else "the evidence file does not exist")
    data, issue = parse_json(text, unique_keys=True)
    if issue:
        raise EvidenceError(f"the evidence file is not usable JSON ({issue})")
    return validate(data)


def validate(data: Any) -> dict[str, Any]:
    def need(ok: bool, message: str) -> None:
        if not ok:
            raise EvidenceError(message)

    def fields(value: Any, where: str, required: set[str], optional: set[str] = frozenset()) -> None:
        need(isinstance(value, dict), f"{where} must be an object")
        need(required <= set(value) <= required | optional, f"{where} must have the fields {', '.join(sorted(required))}" + (f" and may have {', '.join(sorted(optional))}" if optional else "") + ", and no others")
    fields(data, "the evidence file", {"schema_version", "agent", "scope", "capture", "files", "instruction_events"}, {"repository_revision"})
    need(type(data["schema_version"]) is int and data["schema_version"] == SCHEMA_VERSION, f"schema_version must be {SCHEMA_VERSION}")
    fields(data["agent"], "agent", {"id"}, {"version"})
    need(isinstance(data["agent"]["id"], str) and data["agent"]["id"] in NAMES, "agent.id must be one of " + ", ".join(NAMES))
    version = data["agent"].get("version", "")
    need(isinstance(version, str) and (not version or parse_version(version) is not None) and len(version) <= 40, "agent.version must look like 2.1.346")
    need(data["scope"] == "." or (isinstance(data["scope"], str) and is_plain_relative(data["scope"])), 'scope must be "." or a relative folder')
    fields(data["capture"], "capture", {"source", "completeness"})
    need(isinstance(data["capture"]["source"], str) and data["capture"]["source"] in SOURCES, "capture.source must be one of " + ", ".join(SOURCES))
    need(data["capture"]["completeness"] in COMPLETENESS, "capture.completeness must be one of " + ", ".join(COMPLETENESS))
    revision = data.get("repository_revision", "")
    need(isinstance(revision, str) and re.fullmatch(r"[0-9a-f]{0,64}", revision) is not None, "repository_revision must be a commit id")
    need(isinstance(data["files"], dict) and len(data["files"]) <= MAX_EVENTS and all(is_plain_relative(k) and isinstance(v, str) and re.fullmatch(r"[0-9a-f]{64}|unreadable", v)
                                                                                    for k, v in data["files"].items()), "files must map relative paths to SHA-256 hashes")
    events = data["instruction_events"]
    need(isinstance(events, list) and len(events) <= MAX_EVENTS, f"instruction_events must be a list of at most {MAX_EVENTS}")
    for event in events:
        fields(event, "each instruction event", {"path", "event", "phase"})
        need(isinstance(event["path"], str) and is_plain_relative(event["path"]), "each event path must be a relative path inside the project")
        need(event["event"] == "loaded", 'each event must be "loaded"')
        need(event["phase"] in PHASES, "each event phase must be one of " + ", ".join(PHASES))
    return data


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = re.search(r"(?<![\d.])(\d{1,5})\.(\d{1,5})\.(\d{1,6})(?![\d.])", text[:200])
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def read_raw(path: Path) -> str:
    """The hook log the user names. It may be outside the project, so it is only ever read."""
    try:
        if not path.is_file():
            raise EvidenceError("the hook log does not exist or is not a regular file")
        with open(path, "rb") as handle:
            raw = handle.read(MAX_RAW_BYTES + 1)
    except OSError:
        raise EvidenceError("the hook log cannot be read") from None
    if len(raw) > MAX_RAW_BYTES:
        raise EvidenceError(f"the hook log is larger than {MAX_RAW_BYTES:,} bytes")
    return raw.decode("utf-8", errors="replace")


def _records(text: str) -> list[dict[str, Any]]:
    """JSON objects one after another, with or without line breaks, as `cat >> file` leaves them."""
    decoder, at, found = json.JSONDecoder(), 0, []
    if json_depth_exceeds(text):
        raise EvidenceError("the hook log is nested too deeply")
    while True:
        while at < len(text) and text[at].isspace():
            at += 1
        if at == len(text):
            return found
        try:
            value, at = decoder.raw_decode(text, at)
        except (ValueError, RecursionError):
            raise EvidenceError(f"record {len(found) + 1} of the hook log is not JSON") from None
        if not isinstance(value, dict):
            raise EvidenceError(f"record {len(found) + 1} of the hook log is not an object")
        found.append(value)


def from_claude_hook(text: str, given_root: Path, files: Files, version: str = "", complete: bool = False, revision: str = "") -> tuple[dict[str, Any], dict[str, int]]:
    """(evidence of the last session in the log, what was left out). Only relative paths and phases are kept."""
    records = [r for r in _records(text) if r.get("hook_event_name") == "InstructionsLoaded" and isinstance(r.get("file_path"), str) and isinstance(r.get("session_id"), str)]
    main = [r for r in records if "agent_id" not in r]  # subagents start with instructions of their own
    if not main:
        raise EvidenceError("the hook log has no InstructionsLoaded record of a main session")
    session = [r for r in main if r["session_id"] == main[-1]["session_id"]]
    bases = list(dict.fromkeys((str(files.root), os.path.abspath(given_root))))

    def inside(value: Any) -> str | None:
        for base in bases:
            try:
                return Path(value).relative_to(base).as_posix()
            except (TypeError, ValueError):
                continue
        return None
    first = next((r for r in session if r.get("load_reason") == "session_start"), session[0])
    scope = inside(first.get("cwd"))
    if scope is None:
        raise EvidenceError("the last session in the hook log was not started inside this project")
    phases: dict[str, str] = {}
    included: list[tuple[str, str]] = []
    left = {"outside_project": 0, "other_sessions": len({r["session_id"] for r in main}) - 1, "subagent_records": len(records) - len(main)}
    for record in session:
        rel = inside(record["file_path"])
        if rel is None or not is_plain_relative(rel):
            left["outside_project"] += 1
            continue
        reason = record.get("load_reason")
        if reason == "compact":
            continue  # loaded before, and loaded again after the conversation was shortened
        if reason == "include":
            included.append((rel, inside(record.get("parent_file_path")) or ""))
        elif phases.get(rel) != "startup":
            phases[rel] = _STARTUP_REASONS.get(str(reason), "on_demand")
    # An imported file loads when its parent does. The hook runs in the background, so records come in any order.
    for _ in range(MAX_IMPORT_DEPTH):
        for rel, parent in included:
            if phases.get(rel) != "startup" and parent in phases:
                phases[rel] = phases[parent]
    for rel, _ in included:
        phases.setdefault(rel, "on_demand")  # parent not known: claim the least
    known = parse_version(version)
    evidence = {"schema_version": SCHEMA_VERSION, "agent": {"id": "claude", **({"version": ".".join(map(str, known))} if known else {})}, "scope": scope,
                **({"repository_revision": revision} if revision else {}), "capture": {"source": "claude-code-hook", "completeness": "startup" if complete else "partial"},
                "files": fingerprint(files), "instruction_events": [{"path": p, "event": "loaded", "phase": phase} for p, phase in sorted(phases.items())[:MAX_EVENTS]]}
    return validate(evidence), left


def reconcile(evidence: dict[str, Any], files: Files, known: dict[str, Any], agents: list[str]) -> dict[str, Any]:
    """The evidence next to the prediction. `used` is False when it is about something else than what is here."""
    agent, scope = evidence["agent"]["id"], evidence["scope"]
    out = {"used": False, "agent": agent, "agent_version": evidence["agent"].get("version", ""), "scope": scope, **evidence["capture"],
           "repository_revision": evidence.get("repository_revision", ""), "problems": [], "comparisons": []}
    now = fingerprint(files)
    different = sorted(p for p in {*now, *evidence["files"]} if now.get(p) != evidence["files"].get(p))
    if agent not in agents:
        out["problems"].append({"code": "agent-mismatch", "message": f"It is about {NAMES[agent]}, which --agents leaves out."})
    if scope != "." and scope not in files.inventory["dirs"]:
        out["problems"].append({"code": "scope-mismatch", "message": "It is about a folder that does not exist here."})
    if different:
        out["problems"].append({"code": "files-mismatch", "message": f"{len(different)} instruction or settings file(s) differ from the ones it was recorded with, for example {different[0]}."})
    if out["problems"]:
        return out
    out["used"] = True
    view = build_view(agent, files, "" if scope == "." else scope)
    startup, later = ({files.real(e["path"]) for e in evidence["instruction_events"] if e["phase"] == phase} for phase in PHASES)
    complete = evidence["capture"]["completeness"] == "startup"
    predicted = {x["resolves_to"]: x["path"] for x in view["always"]}

    def add(path: str, state: str, reported: str, outcome: str) -> None:
        out["comparisons"].append({"path": path, "predicted": state, "reported": reported, "outcome": outcome})
    for real, path in predicted.items():
        seen = real in startup
        add(path, "always", "startup" if seen else "on_demand" if real in later else "", "agrees" if seen else "not-reported" if complete and _would_report(evidence, path) else "not-settled")
    for real in sorted(startup - set(predicted)):
        add(real, loading_state(known, view, real, files.present), "startup", "not-predicted")
    for real in sorted(later - startup - set(predicted)):
        state = loading_state(known, view, real, files.present)
        add(real, state, "on_demand", "agrees" if state == "conditional" else "not-predicted")
    return out


def _would_report(evidence: dict[str, Any], path: str) -> bool:
    if evidence["capture"]["source"] != "claude-code-hook" or not path.endswith("AGENTS.md"):
        return True
    version = parse_version(evidence["agent"].get("version", ""))
    return version is not None and version >= CLAUDE_REPORTS_AGENTS_MD


def apply(result: dict[str, Any], results: list[dict[str, Any]], files: Files) -> list[dict[str, Any]]:
    """Contract results with the evidence taken into account. It can confirm a contract or fail it. It cannot turn a
    predicted failure into a pass: the two then disagree, and that is unknown until someone looks."""
    if not result["used"]:
        return results
    level = "synthetic" if result["source"] == "synthetic" else "observed"
    seen = {files.real(c["path"]): c for c in result["comparisons"]}
    out = []
    for item in results:
        row = seen.get(files.real(item["path"])) if item["kind"] == "instruction_loaded" and (item["agent"], item["scope"]) == (result["agent"], result["scope"]) else None
        if row:
            enough = row["reported"] == "startup" or (row["reported"] == "on_demand" and item["expected"]["state"] == "conditional")
            prediction = {"status": item["status"], "reason_code": item["reason_code"]}
            if enough and item["status"] in ("pass", "unknown"):
                item = {**item, "status": "pass", "evidence_level": level, "reason_code": "reported", "reason": f"{NAMES[item['agent']]} reported loading {item['path']}.", "prediction": prediction}
            elif enough:
                item = {**item, "status": "unknown", "evidence_level": "unavailable", "reason_code": "evidence-disagrees", "prediction": prediction,
                        "reason": f"{NAMES[item['agent']]} reported loading {item['path']}, but by the documented rules it should not: {item['reason']}"}
            elif row["outcome"] == "not-reported" and item["status"] != "fail":
                item = {**item, "status": "fail", "evidence_level": level, "reason_code": "not-reported", "prediction": prediction,
                        "reason": f"{NAMES[item['agent']]} was expected to load {item['path']} at the start, but a complete capture does not list it."}
        out.append(item)
    return out
