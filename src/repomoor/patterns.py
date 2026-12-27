"""Do the file patterns of a rule match anything? Only syntax the vendor documents is judged.

The same pattern means different things: Claude Code matches `*.md` in every folder, while the tables of
Cursor and GitHub Copilot say the root only. So a pattern is called dead only if no reading of it matches.
Matching is done by hand rather than with regular expressions, which repeated stars can make very slow.
"""
from __future__ import annotations

import re

MAX_PATTERNS = 200  # per project; rules beyond that are not judged
MAX_LENGTH = 300
MAX_VARIANTS = 64
BRACES = {"claude"}  # who documents {a,b}
# [abc], ?, ! and escapes are either undocumented or need rules we do not implement.
UNSUPPORTED = re.compile(r"[\[\]?!\\]")


def split_patterns(raw: str) -> list[str]:
    """Patterns from a comma-separated value or an inline YAML list. Commas inside braces do not separate."""
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1]
    out, depth, current = [], 0, ""
    for ch in raw:
        depth += (ch == "{") - (ch == "}" and depth > 0)
        if ch == "," and depth == 0:
            out.append(current)
            current = ""
        else:
            current += ch
    return [p for p in (x.strip().strip("'\"").strip() for x in (*out, current)) if p]


def _expand(pattern: str) -> list[str] | None:
    """Every variant of {a,b}, or None for nested, unbalanced or too many braces."""
    variants = [pattern]
    while any("{" in v or "}" in v for v in variants):
        grown = []
        for variant in variants:
            match = re.match(r"([^{}]*)\{([^{}]*)\}(.*)$", variant)
            if not match:
                return None
            grown += [match.group(1) + part + match.group(3) for part in match.group(2).split(",")]
        if len(grown) > MAX_VARIANTS:
            return None
        variants = grown
    return variants


def _name_matches(name: str, pattern: str) -> bool:
    """`*` matches any run of characters within one path part."""
    pieces = pattern.split("*")
    if len(pieces) == 1:
        return name == pattern
    if not name.startswith(pieces[0]) or not name.endswith(pieces[-1]) or len(name) < len(pieces[0]) + len(pieces[-1]):
        return False
    at, end = len(pieces[0]), len(name) - len(pieces[-1])
    for piece in pieces[1:-1]:
        found = name.find(piece, at, end)
        if found < 0:
            return False
        at = found + len(piece)
    return True


def _path_matches(parts: list[str], pattern: list[str]) -> bool:
    """`**` matches any number of folders, none included; at the end it needs at least one part."""
    i = j = 0
    star, mark = -1, 0
    while i < len(parts):
        if j < len(pattern) and pattern[j] == "**":
            star, mark = j, i
            j += 1
        elif j < len(pattern) and _name_matches(parts[i], pattern[j]):
            i, j = i + 1, j + 1
        elif star >= 0:
            mark += 1
            i, j = mark, star + 1
        else:
            return False
    return all(p == "**" for p in pattern[j:]) and not (j < len(pattern) and star < 0)


def judge(vendor: str, pattern: str, files: list[list[str]], hidden: list[str]) -> bool | None:
    """True: matches a file. False: matches none, however it is read. None: not judged.
    `files` are split paths below the rule's base folder; `hidden` are folders whose contents were not listed."""
    if len(pattern) > MAX_LENGTH or UNSUPPORTED.search(pattern) or pattern.endswith("/") or "//" in pattern:
        return None
    variants = _expand(pattern) if vendor in BRACES else None if "{" in pattern or "}" in pattern else [pattern]
    if variants is None:
        return None
    plans = []
    for variant in variants:
        text = variant[1:] if vendor == "claude" and variant.startswith("/") else variant
        if text.startswith(("/", "./", "../")) or not text or any(".." == part for part in text.split("/")):
            return None
        parts = text.split("/")
        if any("**" in part and part != "**" for part in parts):
            return None
        fixed = "/".join(parts[:next((n for n, p in enumerate(parts) if "*" in p), len(parts))])
        if any((h + "/").startswith(fixed + "/") or (fixed + "/").startswith(h + "/") for h in hidden) and fixed:
            return None  # it may be about files that are not listed, such as build output
        plans.append(parts)
        if len(parts) == 1 and parts != ["**"] and text == variant:
            plans.append(["**", *parts])  # the generous reading: that name in any folder
    lowered = [[p.lower() for p in plan] for plan in plans]
    nearly = False
    for path in files:
        if any(_path_matches(path, plan) for plan in plans):
            return True
        nearly = nearly or any(_path_matches([p.lower() for p in path], plan) for plan in lowered)
    return None if nearly else False  # differs only in case: some systems would match it
