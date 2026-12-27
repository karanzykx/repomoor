"""Draft a short AGENTS.md from commands the project itself defines.

Published research found that long generated overviews do not help agents finish tasks and cost
more, so this stays with what a manifest proves and leaves the rest for a human to fill in.
"""
from __future__ import annotations

import re
from typing import Any

from .checks import make_targets, package_managers
from .fs import read_bounded
from .loading import Files
from .parsing import parse_json

WANTED = ("dev", "start", "build", "test", "test:unit", "test:e2e", "e2e", "lint", "typecheck", "type-check", "check", "format", "fmt")


def verified_commands(files: Files) -> list[tuple[str, str]]:
    """(command, the file that proves it), root project only."""
    found: list[tuple[str, str]] = []
    text, _ = read_bounded(files.root, "package.json")
    data, _ = parse_json(text) if text else (None, None)
    if isinstance(data, dict):
        managers = package_managers(files)
        tool = next(iter(managers)) if len(managers) == 1 else "npm"
        found.append((f"{tool} install", "package.json"))
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        found += [(f"{tool} run {n}", "package.json") for n in WANTED if n in scripts
                  and "no test specified" not in str(scripts[n])]
    goals = make_targets(files)
    if goals and "Makefile" in files.present:
        found += [(f"make {n}", "Makefile") for n in WANTED if n in goals]
    pyproject = read_bounded(files.root, "pyproject.toml")[0] or ""
    if "uv.lock" in files.present:
        found.append(("uv sync", "uv.lock"))
    elif "poetry.lock" in files.present:
        found.append(("poetry install", "poetry.lock"))
    runner = "uv run " if "uv.lock" in files.present else "poetry run " if "poetry.lock" in files.present else ""
    if re.search(r"(?m)^\[tool\.pytest", pyproject) or "pytest.ini" in files.present:
        found.append((runner + "pytest", "pytest.ini" if "pytest.ini" in files.present else "pyproject.toml"))
    for tool, command in (("ruff", "ruff check ."), ("mypy", "mypy .")):
        if re.search(rf"(?m)^\[tool\.{tool}[\].]", pyproject):
            found.append((runner + command, "pyproject.toml"))
    if "Cargo.toml" in files.present:
        found += [("cargo build", "Cargo.toml"), ("cargo test", "Cargo.toml")]
    if "go.mod" in files.present:
        found += [("go build ./...", "go.mod"), ("go test ./...", "go.mod")]
    if "Package.swift" in files.present:
        found += [("swift build", "Package.swift"), ("swift test", "Package.swift")]
    return found


def draft(files: Files, name: str) -> dict[str, Any]:
    commands = verified_commands(files)
    lines = [f"# {name}", "", "<!-- Keep this short. Delete anything an agent could work out by reading the code. -->", ""]
    if commands:
        width = max(len(c) for c, _ in commands)
        lines += ["## Commands", "", "```sh", *(f"{c.ljust(width)}  # from {src}" for c, src in commands), "```", ""]
    lines += ["## Rules", "", "<!-- What do newcomers get wrong here? One line each. For example: files that must not be edited",
              "     by hand, the one right way to run a single test, or a convention no linter enforces. -->", "", "- TODO", ""]
    return {"text": "\n".join(lines), "commands": [{"command": c, "source": s} for c, s in commands]}
