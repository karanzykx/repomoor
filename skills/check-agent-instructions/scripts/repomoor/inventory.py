"""One bounded, read-only walk that lists what the agent checks need. Names only; no file bodies
except .gitignore and .gitmodules. Symlinked directories are never entered."""
from __future__ import annotations

import collections
from fnmatch import fnmatch
import os
from pathlib import Path
import re
from typing import Any

from .fs import resolves_inside, safe_read
from .scanner import MAX_DIR_ENTRIES, SKIP_DIRS

MAX_FILES = 60_000
MAX_DIRS = 12_000
MAX_DEPTH = 14
AGENT_DIRS = {".claude", ".cursor", ".github", ".gemini", ".codex"}


def gitignore_patterns(root: Path) -> list[str]:
    """Root .gitignore patterns. Negations are dropped, so matching errs towards 'ignored'."""
    lines = (safe_read(root, ".gitignore") or "").splitlines()
    return [x.strip() for x in lines if x.strip() and not x.startswith(("#", "!"))][:500]


def is_ignored(rel: str, patterns: list[str]) -> bool:
    """Approximate gitignore match, used to stay quiet about files that are not meant to be committed."""
    parts = rel.strip("/").split("/")
    prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
    for raw in patterns:
        pattern = raw.rstrip("/")
        if "/" in pattern:
            pattern = pattern.lstrip("/").replace("**/", "*")
            if any(fnmatch(p, pattern) for p in prefixes):
                return True
        elif any(fnmatch(part, pattern) for part in parts):
            return True
    return False


def missing_submodules(root: Path, files: list[str]) -> set[str]:
    """Git submodules that were not downloaded, as after a plain clone. What is in them is not known."""
    named = re.findall(r"(?m)^[ \t]*path[ \t]*=[ \t]*(\S[^\r\n]*)$", safe_read(root, ".gitmodules") or "")[:200]
    wanted = {x.strip().strip('"').strip("/") for x in named} - {"", "."}
    for rel in files if wanted else ():
        parts = rel.split("/")
        wanted -= {"/".join(parts[:i]) for i in range(1, len(parts))}
    return wanted


def take_inventory(root: Path) -> dict[str, Any]:
    patterns = gitignore_patterns(root)
    # With negations a skipped folder could hide a wanted file, so only prune when there are none.
    prune = not any(x.startswith("!") for x in (safe_read(root, ".gitignore") or "").splitlines())
    files: list[str] = []
    dirs: set[str] = set()
    linked_dirs: list[str] = []
    unlisted: list[str] = []
    skipped: set[str] = set()
    listed: set[str] = set()  # folders whose every entry was seen
    truncated = False
    queue: collections.deque[tuple[str, int]] = collections.deque([("", 0)])
    while queue:
        rel_dir, depth = queue.popleft()
        try:
            with os.scandir(root / rel_dir) as handle:
                entries, whole = [], True
                for entry in handle:
                    if len(entries) == MAX_DIR_ENTRIES:
                        truncated, whole = True, False
                        break
                    entries.append(entry)
        except OSError:
            unlisted.append(rel_dir or ".")
            continue
        if whole:
            listed.add(rel_dir)
        for entry in sorted(entries, key=lambda e: e.name):
            rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
            try:
                if entry.is_symlink():
                    target = resolves_inside(root, rel)
                    if target and (root / target).is_file():
                        files.append(rel)
                    else:
                        linked_dirs.append(rel)
                elif entry.is_dir(follow_symlinks=False):
                    dirs.add(rel)
                    if entry.name in SKIP_DIRS or entry.name == ".git" or rel == ".claude/worktrees":
                        skipped.add(rel)
                        continue
                    if prune and entry.name not in AGENT_DIRS and is_ignored(rel, patterns):
                        skipped.add(rel)
                        continue
                    if depth >= MAX_DEPTH or len(dirs) >= MAX_DIRS:
                        truncated = True
                    else:
                        queue.append((rel, depth + 1))
                elif entry.is_file(follow_symlinks=False):
                    files.append(rel)
            except OSError:
                continue
        if len(files) >= MAX_FILES:
            truncated = truncated or bool(queue)
            break
    submodules = missing_submodules(root, files)
    skipped |= submodules
    return {"files": files, "submodules": submodules, "dirs": dirs, "linked": linked_dirs, "ignore": patterns, "truncated": truncated, "unlisted": unlisted, "skipped": skipped,
            "listed": listed}
