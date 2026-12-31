"""Findings: instructions an agent never sees, and instructions that are no longer true.

Precision over recall. A linter that cries wolf gets ignored, so anything that cannot be
settled from the files themselves is either a note or left out.
"""
from __future__ import annotations

import posixpath
from pathlib import Path
import re
from typing import Any

from .fs import read_bounded
from .inventory import is_ignored
from .loading import (CLAUDE_FILES, KNOWN_NAMES, NAMES, RULE_FOLDERS, VIEWS, Files, View, below, build_view, chain, codex_settings, expand, fenced_lines, frontmatter,
                      imports_of, instruction_files, join, split_code)
from .parsing import parse_json
from .scanner import SKIP_DIRS

LEVELS = ("error", "warning", "note")
# Findings that depend on having seen the whole project.
NEEDS_FULL_SCAN = {"rule-matches-nothing", "missing-path", "missing-script", "missing-make-target"}
# Stable codes: part of the JSON contract. Add new ones, never rename.
FINDING_CODES = {
    "agent-reads-nothing": "The repository has instructions, but not in a file this agent reads.",
    "agents-md-hidden": "A CLAUDE.md file makes Claude Code skip AGENTS.md.",
    "nested-agents-md-hidden": "A CLAUDE.md file makes Claude Code skip AGENTS.md files in subfolders.",
    "duplicate-instructions": "AGENTS.md and CLAUDE.md are separate copies of the same text.",
    "override-hides-agents-md": "AGENTS.override.md makes Codex skip AGENTS.md in the same folder.",
    "instructions-lost": "Only in comparisons: an agent stopped loading a file that still exists.",
    "over-codex-limit": "Codex stops adding instructions at its size limit.",
    "long-always-loaded": "A file over 200 lines is loaded into every session.",
    "rule-matches-nothing": "A rule file loads only for certain files, and none of its patterns matches a file.",
    "rule-never-loads": "A rule file is in the right folder but its name or header keeps it from loading.",
    "name-case": "The file name has the wrong upper/lower case, which matters on Linux.",
    "unreadable": "The file could not be read (too large, not a regular file, or a link leaving the project).",
    "broken-import": "An @import points to a file that does not exist.",
    "missing-path": "The text mentions a path that does not exist.",
    "missing-script": "The text mentions an npm-style script that no package.json defines.",
    "missing-make-target": "The text mentions a make target that no Makefile defines.",
    "wrong-package-manager": "The text uses a different package manager than the lockfile.",
}
LOCKFILES = {"package-lock.json": "npm", "npm-shrinkwrap.json": "npm", "pnpm-lock.yaml": "pnpm",
             "yarn.lock": "yarn", "bun.lock": "bun", "bun.lockb": "bun"}
# Lines like "do not edit dist/x" or "create src/new.ts" name paths that may rightly be absent.
HEDGED = re.compile(r"\b(creat\w*|generat\w*|never|don'?t|do not|must not|avoid|delet\w*|remov\w*|e\.g|for example|examples?|such as|"
                    r"deprecated|legacy|no longer|used to|output\w*|writes?|written|will be|if (?:it|they|present|you)|optional\w*|renam\w*|"
                    r"add(?:s|ed|ing)? (?:a|an|new|your)|new|instead of|gitignored|untracked|not committed|template|placeholder|like|repository|upstream)\b|github\.com/", re.I)
# Folders that tools fill at run time, so their absence from a checkout proves nothing.
RUNTIME_DIRS = {"screenshots", "logs", "log", "tmp", "temp", "reports", "results", "test-results", "artifacts"}
PLACEHOLDER = re.compile(r"(?:^|[/._-])(?:foo|bar|baz|qux|xxx+|your|my|some|example|sample|path|name)(?=$|[/._-])", re.I)
PATH = re.compile(r"^(?:\./)?[\w.@+-][\w.@+()\[\]-]*(?:/[\w.@+()\[\]-]+)*/?$")
# Bounded repeats: instruction files are untrusted, and open-ended ones turn quadratic on hostile text.
LINK = re.compile(r"\]\(<?([^()<>\s#]{1,300})(?:#[^()<>\s]{0,300})?>?\)")
RUN = re.compile(r"\b(npm|pnpm|yarn|bun) run ([A-Za-z0-9][\w:.-]*)(?![\w:.*<{/$-])")
MAKE = re.compile(r"(?:^|&&|;|\$ )[ \t]*make ([A-Za-z][\w.-]*)(?![\w=*<{/$.-])")
PM_USE = re.compile(r"(?:^|&&|;|\$ )[ \t]*(npm|pnpm|yarn|bun) (?:install|i|ci)[ \t]*(?=$|&&|;|#)")
MAX_FINDINGS_PER_FILE = 200
MAX_LINE = 4000  # no real instruction line is longer; every check on a line is at least linear in its length


def finding(level: str, code: str, path: str, message: str, fix: str = "", line: int = 0, agent: str = "",
            subject: str = "", measure: tuple[int, int, str] | None = None) -> dict[str, Any]:
    """`subject` is what the finding is about inside `path`: a mentioned path, a script, another file.
    With code, agent, path and scope it identifies the finding; see `identity`. `measure` is (value, limit, unit)."""
    assert level in LEVELS and code in FINDING_CODES, code
    return {"level": level, "code": code, "path": path, "line": line, "agent": agent, "message": message, "fix": fix,
            "subject": subject, "scope": "",
            "measure": {"value": measure[0], "limit": measure[1], "unit": measure[2]} if measure else None}


def identity(item: dict[str, Any]) -> tuple[str, str, str, str, str]:
    """Stable across versions of a project: never the message, the line or a measured size."""
    # The Codex limit is about the whole chain of files, so the file that happens to be last is not part of it.
    path = "" if item["code"] == "over-codex-limit" else item["path"]
    return item["code"], item["agent"], path, item["subject"], item["scope"]


def _visible(text: str) -> str:
    return re.sub(r"\s+", " ", frontmatter(text)[1]).strip()


def _similar(a: str, b: str) -> bool:
    """Mostly the same lines, ignoring the title and blank lines."""
    first, second = ({x.strip() for x in t.splitlines() if x.strip() and not x.startswith("# ")} for t in (a, b))
    return bool(first and second) and len(first & second) >= 0.8 * max(len(first), len(second))


def visibility_findings(files: Files, views: list[View], start: str, chosen: bool) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    folders = chain(start)
    everything = instruction_files(files)
    fixes = {
        "claude": "Create CLAUDE.md containing the line @AGENTS.md",
        "codex": "Move the shared instructions to AGENTS.md",
        "copilot": "Move the shared instructions to AGENTS.md",
        "cursor": "Move the shared instructions to AGENTS.md",
        "gemini": 'Create .gemini/settings.json with {"context": {"fileName": ["AGENTS.md", "GEMINI.md"]}}',
    }
    shared = [f for f in everything if posixpath.dirname(f) in folders or f.startswith((".claude/", ".cursor/", ".github/"))]
    for view in views:
        if shared and not view.loads and not view.later:
            fix = fixes[view.agent]
            if view.agent == "gemini" and "AGENTS.md" not in files.present:
                fix = "Move the shared instructions to AGENTS.md, then " + fix[0].lower() + fix[1:]
            found.append(finding("warning" if chosen else "note", "agent-reads-nothing", "",
                                 f"{NAMES[view.agent]} reads none of the instruction files in this project.", fix, agent=view.agent))
    ids = {v.agent: v for v in views}
    if "claude" in ids:
        view = ids["claude"]
        for folder in folders:
            shared_file = join(folder, "AGENTS.md")
            if shared_file not in files.present or view.has(shared_file):
                continue
            blocker = next((join(d, n) for d in folders for n in CLAUDE_FILES if join(d, n) in files.present), None)
            if not blocker:
                continue
            ours, theirs = files.text(shared_file), files.text(blocker)
            if not ours.strip():
                continue
            line = "@" + posixpath.relpath(shared_file, posixpath.dirname(blocker) or ".")
            if _visible(ours) == _visible(theirs) or _similar(ours, theirs):
                found.append(finding("warning", "duplicate-instructions", blocker,
                                     f"{blocker} repeats {shared_file}. The two copies will drift apart as people edit one of them.",
                                     f"Keep the text in {shared_file} and reduce {blocker} to the line {line}", agent="claude", subject=shared_file))
                continue
            told = "AGENTS.md" in theirs
            private = blocker.endswith("CLAUDE.local.md")
            message = f"Claude Code does not load {shared_file}, because {blocker} exists."
            if told:
                message += f" {blocker} mentions AGENTS.md in words, so Claude sees it only if it decides to open the file."
            if private:
                message += " It is a personal file, so this affects only people who have one."
            found.append(finding("warning", "agents-md-hidden", blocker, message, f"Add the line {line} to {blocker}", agent="claude", subject=shared_file))
        named, told = _pointers(files, ids["claude"])
        hidden: dict[str, list[str]] = {}
        for item in ids["claude"].unread:
            rel = item["path"]
            if posixpath.basename(rel) == "AGENTS.md" and item["cause"] and below(rel, start, folders) and not is_docs_like(rel) and files.text(rel).strip() \
                    and join(posixpath.dirname(rel), "SKILL.md") not in files.present:
                hidden.setdefault(item["cause"], []).append(rel)
        for cause, paths in sorted(hidden.items()):
            alone = [] if told else [p for p in paths if p not in named]
            shown = alone or paths
            listed = ", ".join(shown[:3]) + (f" and {len(shown) - 3} more" if len(shown) > 3 else "")
            message = f"Claude Code does not load {len(shown)} AGENTS.md file(s) in subfolders by itself, because {cause} exists: {listed}."
            if not alone:
                message += " The instructions it does load tell agents to read them, so Claude sees them only if it opens them."
            elif len(paths) > len(alone):
                message += f" {len(paths) - len(alone)} more are named in the instructions it does load, so it may open those."
            found.append(finding("warning" if alone else "note", "nested-agents-md-hidden", cause, message,
                                 "Add a CLAUDE.md with the line @AGENTS.md next to each of them", agent="claude", measure=(len(alone), 0, "files") if alone else None))
    if "codex" in ids:
        view = ids["codex"]
        for folder in folders:
            override, plain = join(folder, "AGENTS.override.md"), join(folder, "AGENTS.md")
            if view.has(override) and plain in files.present:
                found.append(finding("warning", "override-hides-agents-md", override, f"Codex reads {override} and skips {plain}.",
                                     f"Delete {override} once the override is no longer needed", agent="codex", subject=plain))
        limit, _ = codex_settings(files)
        total = view.chain_bytes
        if total > limit:
            # Codex's guide says the limit covers all files together; its settings page says each file. Certain only if one file is too big.
            alone = view.chain_largest > limit
            found.append(finding("error" if alone else "warning", "over-codex-limit", view.chain_end,
                                 f"Codex stops at {limit:,} bytes and these files add up to {total:,}, so the end {'is' if alone else 'may be'} lost.",
                                 "Shorten the files, or move part of them into subfolders", agent="codex", measure=(total, limit, "bytes")))
    seen: set[str] = set()
    for view in views:
        for item in view.loads:
            if item["lines"] > 200 and item["path"] not in seen and view.agent == "claude":
                seen.add(item["path"])
                found.append(finding("note", "long-always-loaded", item["path"],
                                     f"{item['lines']} lines (about {item['tokens']:,} tokens) go into every Claude Code session. Anthropic suggests staying under 200 lines.",
                                     "Move parts that matter for some files only into .claude/rules/ with a paths: header", measure=(item["lines"], 200, "lines")))
        for item in view.later:
            if item["matches_files"] is False:
                found.append(finding("warning", "rule-matches-nothing", item["path"],
                                     f"{NAMES[view.agent]} loads this rule only {item['when']}, and no file here matches.", "Update the patterns or delete the rule", agent=view.agent))
        for item in view.unread:
            if item["path"] not in view.on_purpose and (".cursor/rules/" in item["path"] or ".github/instructions/" in item["path"]):
                found.append(finding("warning", "rule-never-loads", item["path"], f"{NAMES[view.agent]} does not load this file: {item['why']}.", agent=view.agent))
    lower = {n.lower(): n for n in ("AGENTS.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md")}
    for rel in sorted(files.present):
        name = posixpath.basename(rel)
        wanted = lower.get(name.lower())
        if wanted and name != wanted and not is_docs_like(rel):
            found.append(finding("warning", "name-case", rel, f"{name} should be spelled {wanted}. Agents on Linux will not find it.", f"Rename it to {join(posixpath.dirname(rel), wanted)}"))
    for rel in everything:
        files.text(rel)
    for rel, issue in sorted(files.issues.items()):
        found.append(finding("warning", "unreadable", rel, f"Could not check this file ({issue})."))
    return found


READ = re.compile(r"\b(?:read|use|follow|check|consult|locate|see|open|attach|load)\b", re.I)
WHICHEVER = re.compile(r"\b(?:closest|nearest|most[- ]specific|nested|its|their|own|area|right|relevant|each|every|any|package|folder|directory|subfolder|subdirectory)\b", re.I)


def _pointers(files: Files, view: View) -> tuple[set[str], bool]:
    """(AGENTS.md files that the loaded instructions name by path, whether they tell agents in general to read the
    one for the folder they work in). Written pointers do not load a file, but an agent may well follow them."""
    named: set[str] = set()
    told = False
    for item in view.loads:
        lines = files.text(item["path"]).splitlines()
        base = posixpath.dirname(files.real(item["path"]))
        for number, line in enumerate(lines):
            if "AGENTS.md" not in line or len(line) > MAX_LINE or line.startswith("#"):
                continue
            for match in re.finditer(r"[\w.@/-]{1,300}/AGENTS\.md", line):
                for home in (base, ""):
                    named.add(posixpath.normpath(join(home, match.group(0).lstrip("@"))))
            sentence = " ".join(x for x in lines[max(0, number - 1):number + 2] if len(x) <= MAX_LINE)
            told = told or bool(READ.search(sentence) and WHICHEVER.search(sentence) and _general(line))
    return named, told


def _general(line: str) -> bool:
    """The line speaks of an AGENTS.md without saying which: no path before the name, and not the root file."""
    return bool(re.search(r"(?<![\w/])AGENTS\.md", line)) and not re.search(r"\b(?:root|this file|shared)\b", line, re.I)


def is_docs_like(rel: str) -> bool:
    """docs/agents.md is usually a page about agents, not an instruction file."""
    return any(part.startswith(".") or part.lower() in ("docs", "doc", "content", "site", "website", "www", "pages", "references", "reference", "templates", "_templates")
               for part in rel.split("/")[:-1])


def scripts_of(files: Files) -> tuple[set[str], set[str], int]:
    """(script names, dependency names, package.json files understood) across the project."""
    scripts: set[str] = set()
    deps: set[str] = set()
    count = 0
    for rel in files.named("package.json")[:400]:
        text, _ = read_bounded(files.root, rel)
        data, issue = parse_json(text) if text else (None, "empty")
        if issue or not isinstance(data, dict):
            continue
        count += 1
        for key, into in (("scripts", scripts), ("dependencies", deps), ("devDependencies", deps)):
            if isinstance(data.get(key), dict):
                into.update(data[key])
    return scripts, deps, count


def make_targets(files: Files) -> set[str] | None:
    """Target names, or None when they cannot be known (no Makefile, includes, or pattern rules)."""
    makefiles = files.named("Makefile", "makefile", "GNUmakefile")[:100]
    targets: set[str] = set()
    for rel in makefiles:
        text, _ = read_bounded(files.root, rel)
        if text is None or re.search(r"(?m)^[ \t]*-?s?include\b|^[^\t#\n]*%[^\n]*:|^\$[({]|^[^\t#\n=]*\$[({][^\n=]*:", text):
            return None
        for match in re.finditer(r"(?m)^([\w./ -]+?)[ \t]*::?(?!=)", text):
            targets.update(match.group(1).split())
        for match in re.finditer(r"(?m)^\.PHONY[ \t]*:([^\n]*)", text):
            targets.update(match.group(1).split())
    return targets if makefiles else None


def package_managers(files: Files) -> set[str]:
    found = {pm for name, pm in LOCKFILES.items() if name in files.present}
    text, _ = read_bounded(files.root, "package.json")
    data, _ = parse_json(text) if text else (None, None)
    declared = data.get("packageManager") if isinstance(data, dict) else None
    if isinstance(declared, str) and declared.split("@")[0] in set(LOCKFILES.values()):
        found = {declared.split("@")[0]}
    return found


class Paths:
    def __init__(self, root: Path, inventory: dict[str, Any]) -> None:
        self.root, self.inventory = root, inventory
        self.dirs: set[str] = inventory["dirs"]
        self.files = set(inventory["files"]) | set(inventory["linked"])
        self._tails: set[str] = set()
        self._by_name: dict[str, list[str]] = {}

    def exists(self, rel: str) -> bool:
        rel = rel.rstrip("/")
        if rel in self.files or rel in self.dirs:
            return True
        try:
            return (self.root / rel).exists() or (self.root / rel).is_symlink()
        except (OSError, ValueError):
            return True  # cannot tell, so stay quiet

    def anywhere(self, rel: str) -> bool:
        """The path fits somewhere in the tree, e.g. components/Button.tsx under apps/web/src/."""
        if not self._tails:
            for path in self.files | self.dirs:
                for known in (path, path.rpartition(".")[0]):  # the extension is often left out
                    while known and known not in self._tails:
                        self._tails.add(known)
                        known = known.partition("/")[2]
        return rel.strip("/") in self._tails

    def moved(self, rel: str, near: str) -> str:
        """A hint when exactly one file of that name exists, looking next to the instructions first."""
        name = posixpath.basename(rel)
        if not self._by_name:
            for path in sorted(self.files):
                self._by_name.setdefault(posixpath.basename(path), []).append(path)
        same = self._by_name.get(name, [])
        close = [p for p in same if near and p.startswith(near + "/")]
        best = close if len(close) == 1 else same
        return f"It may have moved to {best[0]}" if len(best) == 1 else ""


def path_claims(text: str) -> list[tuple[int, str, bool]]:
    """(line, path, is a Markdown link) for paths written as `inline code` or [link](path)."""
    lines = text.splitlines()
    claims = []
    fenced = fenced_lines(text)
    for number, line in enumerate(lines, 1):
        if number in fenced or len(line) > MAX_LINE:
            continue
        if "`" not in line and "](" not in line:
            continue
        links = [m.group(1) for m in LINK.finditer(re.sub(r"`[^`\n]+`", "", line))]
        spans = [m.group(1).strip() for m in re.finditer(r"`([^`\n]+)`", line)]
        for value, is_link in [(x, True) for x in links] + [(x, False) for x in spans]:
            if len(value) > 300:
                continue
            value = re.sub(r"(?::\d+(?:-\d+)?|#L?\d+.*)$", "", value)
            if value.startswith(("/", "~", "@", "#", "..")) or "://" in value or "..." in value or value.startswith("mailto:"):
                continue
            if PATH.match(value) and ("/" in value.strip("/") or is_link or value.endswith("/")):
                claims.append((number, value[2:] if value.startswith("./") else value, is_link))
    return claims


def truth_findings(files: Files, inventory: dict[str, Any], targets: list[str]) -> list[dict[str, Any]]:
    """Compare what the instruction files claim with what is in the project."""
    paths = Paths(files.root, inventory)
    scripts, deps, packages = scripts_of(files)
    goals = make_targets(files)
    managers = package_managers(files)
    all_code = {rel: [(n, code) for n, code in split_code(files.text(rel))[1] if len(code) <= MAX_LINE] for rel in targets}
    found: list[dict[str, Any]] = []
    done: set[str] = set()
    for rel in targets:
        real = files.real(rel)
        if real in done:
            continue
        done.add(real)
        text = files.text(rel)
        lines = text.splitlines()
        base = posixpath.dirname(real)
        # Rules folders describe the project, so their paths start at the folder that owns them.
        owner = re.split(r"(?:^|/)\.(?:claude|cursor|github|gemini)(?:/|$)", base)[0]
        out: list[dict[str, Any]] = []
        reported: set[str] = set()

        wording: dict[int, bool] = {}

        def hedged(line: int) -> bool:
            """Checked once per line; an absurdly long line counts as hedged, so nothing is claimed about it."""
            if line not in wording:
                text_of_line = lines[line - 1]
                wording[line] = len(text_of_line) > MAX_LINE or bool(HEDGED.search(text_of_line))
            return wording[line]

        def report(level: str, code: str, subject: str, message: str, fix: str, line: int) -> None:
            if code + subject not in reported:
                reported.add(code + subject)
                out.append(finding(level, code, rel, message, fix, line, subject=subject))

        if posixpath.basename(rel) in KNOWN_IMPORTERS:
            for line, written, target in imports_of(files, rel):
                looks_like_file = written.lower().endswith((".md", ".mdc", ".txt"))
                if target and looks_like_file and not paths.exists(target) and not files.not_downloaded(target):
                    report("error", "broken-import", written, f"@{written} does not exist, so nothing is imported.", "Fix the path or remove the import", line)
        settled: set[str] = set()  # paths that exist or are none of our business, wherever they are mentioned
        for line, claim, is_link in path_claims(text):
            if claim in settled:
                continue
            if len(reported) >= MAX_FINDINGS_PER_FILE:
                break
            clean = claim.rstrip("/")
            parts = clean.split("/")
            if set(parts) & RUNTIME_DIRS or (parts[0].startswith(".") and parts[0] != ".github"):
                continue
            if any(part in SKIP_DIRS for part in parts) or is_ignored(clean, inventory["ignore"]) or PLACEHOLDER.search(clean):
                settled.add(claim)
                continue
            homes = {base, owner, ""}
            places = [posixpath.normpath(join(h, clean)) for h in homes]
            if any(paths.exists(p) or files.not_downloaded(p) for p in places):
                settled.add(claim)
                continue
            if hedged(line):
                continue
            first = parts[0]
            rooted = any(join(h, first) in paths.dirs for h in homes)
            has_ext = bool(re.search(r"\.[A-Za-z][A-Za-z0-9]{0,7}$", clean))
            if not (is_link or (rooted and (has_ext or claim.endswith("/") or clean.count("/") >= 2))):
                continue
            if inventory["truncated"] or paths.anywhere(clean):
                continue
            report("warning", "missing-path", clean, f"{claim} does not exist.", paths.moved(clean, base) or "Update or remove the reference", line)
            settled.add(claim)
        for line, code in all_code[rel]:
            if packages and not inventory["truncated"]:
                for match in RUN.finditer(code):
                    tool, name = match.groups()
                    binary = tool != "npm" and (name in deps or "." in name or not scripts)
                    if name not in scripts and not binary and not hedged(line):
                        report("error", "missing-script", name, f"`{tool} run {name}` will fail: no package.json here has a {name} script.",
                               _closest(name, scripts), line)
            if goals is not None and not inventory["truncated"]:
                for match in MAKE.finditer(code):
                    if match.group(1) not in goals and not hedged(line):
                        report("error", "missing-make-target", match.group(1), f"`make {match.group(1)}` will fail: no Makefile here has that target.",
                               _closest(match.group(1), goals), line)
        if len(managers) == 1 and base == "":
            actual = next(iter(managers))
            uses = [(line, m.group(1)) for line, code in all_code[rel] for m in PM_USE.finditer(code)]
            wrong = [(line, pm) for line, pm in uses if pm != actual and not hedged(line)]
            if wrong and all(pm != actual for _, pm in uses):
                report("warning", "wrong-package-manager", wrong[0][1], f"This tells agents to use {wrong[0][1]}, but the project uses {actual}.", f"Use {actual} in the commands", wrong[0][0])
        found += out[:MAX_FINDINGS_PER_FILE]
        if len(out) > MAX_FINDINGS_PER_FILE or len(reported) >= MAX_FINDINGS_PER_FILE:
            files.capped.add(rel)
    return found


def completeness(files: Files, inventory: dict[str, Any]) -> dict[str, Any]:
    """What was not looked at. Nothing may be called absent, fixed or verified on the strength of it."""
    reasons = []
    if inventory["truncated"]:
        reasons.append({"code": "scan-truncated", "path": "", "message": "The project is larger than the scan limits."})
    reasons += [{"code": "folder-unreadable", "path": p, "message": "The folder could not be listed."} for p in inventory["unlisted"][:20]]
    reasons += [{"code": "file-unreadable", "path": p, "message": f"The file could not be read ({why})."} for p, why in sorted(files.issues.items())]
    reasons += [{"code": "too-many-findings", "path": p, "message": f"Only the first {MAX_FINDINGS_PER_FILE} findings are listed."} for p in sorted(files.capped)]
    reasons += [{"code": "link-not-followed", "path": p, "message": "An instruction file or folder is a link that is not followed."}
                for p in sorted(files.linked) if posixpath.basename(p) in KNOWN_NAMES or ("/" + p).endswith(tuple("/" + r for r in RULE_FOLDERS))]
    return {"status": "partial" if reasons else "complete", "files_known": not (inventory["truncated"] or inventory["unlisted"]), "reasons": reasons}


KNOWN_IMPORTERS = {"CLAUDE.md", "CLAUDE.local.md", "AGENTS.md", "GEMINI.md"}


def _closest(name: str, options: set[str]) -> str:
    """Suggest an existing name that shares a word with the missing one."""
    words = set(re.split(r"[:._-]", name))
    best = sorted((o for o in options if words & set(re.split(r"[:._-]", o))), key=lambda o: (abs(len(o) - len(name)), o))
    return f"Did you mean {best[0]}?" if best else "Update or remove the command"


def check(root: Path, inventory: dict[str, Any], start: str, agents: list[str], chosen: bool, files: Files | None = None) -> dict[str, Any]:
    """Pass `files` to share the instruction files already read, for example with the contracts."""
    files = files or Files(root, inventory)
    views = [VIEWS[a](files, start) for a in agents]
    everything = instruction_files(files)
    imported = [p for rel in everything if posixpath.basename(rel) in KNOWN_IMPORTERS for p in expand(files, rel)[1:] if p.endswith((".md", ".mdc", ".txt"))]
    findings = visibility_findings(files, views, start, chosen) + truth_findings(files, inventory, list(dict.fromkeys(everything + imported)))
    for item in findings:
        if item["agent"]:
            item["scope"] = start or "."  # where the agent was started decides what it reads
    findings.sort(key=lambda f: (LEVELS.index(f["level"]), f["path"], f["line"], f["code"]))
    return {"instruction_files": everything, "agents": [build_view(a, files, start) for a in agents], "findings": findings,
            "counts": {level: sum(f["level"] == level for f in findings) for level in LEVELS},
            "scan_truncated": inventory["truncated"], "completeness": completeness(files, inventory)}
