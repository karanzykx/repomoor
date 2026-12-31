"""Which instruction files each coding agent reads, modelled on the vendors' own documentation.

This is the core of RepoMoor. Every rule here comes from a page in DOCS; docs/AGENT_FILES.md
explains them in prose. Update both together, and move VERIFIED when you re-check the pages.
Only files inside the project are considered: personal, global and organisation-wide
instructions also reach an agent, but RepoMoor never looks at them.
"""
from __future__ import annotations

from pathlib import Path
import posixpath
import re
from typing import Any

from .fs import read_instruction, resolves_inside
from .parsing import parse_json
from .patterns import MAX_PATTERNS, judge, split_patterns

VERIFIED = "2026-12-31"
DOCS = {
    "claude": "https://code.claude.com/docs/en/memory",
    "codex": "https://learn.chatgpt.com/docs/agent-configuration/agents-md",
    "copilot": "https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions",
    "cursor": "https://docs.grok.com/build/agents-window/rules",
    "gemini": "https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/gemini-md.md",
}
NAMES = {
    "claude": "Claude Code", "codex": "Codex", "copilot": "GitHub Copilot (CLI and cloud agent)",
    "cursor": "Cursor", "gemini": "Gemini CLI",
}
CODEX_LIMIT = 32 * 1024
SETTINGS_FILES = {".codex/config.toml": "codex", ".gemini/settings.json": "gemini"}  # project settings that change what loads
CLAUDE_HOPS = 4
CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")
RULE_FOLDERS = (".claude/rules", ".cursor/rules", ".github/instructions")
# How a file reaches an agent. "unknown" is never a synonym for "fine": it means the files do not settle it.
STATES = ("always", "conditional", "not_loaded", "absent", "unknown")
KNOWN_NAMES = ("AGENTS.md", "AGENTS.override.md", "CLAUDE.md", "CLAUDE.local.md", "GEMINI.md")

FENCE = re.compile(r"^[ \t]{0,3}(```+|~~~+)")
IMPORT = re.compile(r"(?:^|(?<=\s))@((?:\\ |[^\s\\`]){1,300})")


def fenced_lines(text: str) -> set[int]:
    """Line numbers (from 1) inside ``` or ~~~ blocks, the fence lines included."""
    inside: set[int] = set()
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        mark = FENCE.match(line)
        if fence or mark:
            inside.add(number)
        if fence and mark and mark.group(1).startswith(fence):
            fence = ""
        elif mark and not fence:
            fence = mark.group(1)
    return inside


def strip_comments(text: str, keep_lines: bool = False) -> str:
    """Remove <!-- ... -->. Plain searching, because a regex goes quadratic on unclosed comments."""
    out, at = [], 0
    while (begin := text.find("<!--", at)) != -1 and (end := text.find("-->", begin + 4)) != -1:
        out.append(text[at:begin])
        if keep_lines:
            out.append("\n" * text.count("\n", begin, end))
        at = end + 3
    return "".join(out) + text[at:]


def split_code(text: str) -> tuple[list[str], list[tuple[int, str]]]:
    """Return (prose lines with code blanked out, [(line number, code text)]). Line numbers start at 1."""
    prose: list[str] = []
    code: list[tuple[int, str]] = []
    fenced = fenced_lines(text)
    for number, line in enumerate(text.splitlines(), 1):
        if number in fenced:
            prose.append("")
            if not FENCE.match(line):
                code.append((number, line))
        elif "`" not in line:
            prose.append(line)
        else:
            code += [(number, m.group(1)) for m in re.finditer(r"`([^`\n]+)`", line)]
            prose.append(re.sub(r"`[^`\n]+`", lambda m: " " * len(m.group(0)), line))
    return prose, code


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Tiny reader for the few flat keys rule files use. Returns ({key: raw value}, body)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = next((i for i, x in enumerate(lines[1:], 1) if x.strip() == "---"), None)
    if end is None:
        return {}, text
    found: dict[str, str] = {}
    key = ""
    for line in lines[1:end]:
        match = re.match(r"([A-Za-z][\w-]*):[ \t]*(.*)$", line)
        if match:
            key = match.group(1)
            found[key] = match.group(2).split(" #")[0].strip().strip("'\"")
        elif key and line.strip().startswith("- "):  # YAML list item under the last key
            found[key] = (found[key] + ", " + line.strip()[2:].strip().strip("'\"")).strip(", ")
    return {k: ("" if v in ("[]", "null", "~") else v) for k, v in found.items()}, "\n".join(lines[end + 1:])


class Files:
    """Cached access to the instruction files of one project."""

    def __init__(self, root: Path, inventory: dict[str, Any]) -> None:
        self.root = root
        self.present = set(inventory["files"])
        self.linked = set(inventory["linked"])  # links to folders, to nothing, or out of the project: never followed
        self.inventory = inventory
        self.issues: dict[str, str] = {}
        self.capped: set[str] = set()
        self._text: dict[str, str] = {}
        self._by_name: dict[str, list[str]] = {}
        for rel in sorted(self.present):
            self._by_name.setdefault(posixpath.basename(rel), []).append(rel)
        self.views: dict[tuple[str, str], dict[str, Any]] = {}
        self._judged: dict[str, dict[str, Any]] = {}
        self._patterns_left = MAX_PATTERNS
        self._split: dict[str, list[list[str]]] = {}
        self.claude_rules = [p for p in sorted(self.present) if "/.claude/rules/" in "/" + p and p.endswith(".md")]

    def text(self, rel: str) -> str:
        if rel not in self._text:
            body, issue = read_instruction(self.root, rel)
            if issue:
                self.issues[rel] = issue
            self._text[rel] = body or ""
        return self._text[rel]

    def judge_rule(self, rel: str, vendor: str, raw: str, home: str = "") -> dict[str, Any]:
        """{"dead": patterns that match no file, "matches": True, False or None when it is not known}."""
        if rel not in self._judged:
            patterns = split_patterns(raw)
            self._patterns_left -= len(patterns)
            if self.inventory["truncated"] or self.inventory["unlisted"] or self._patterns_left < 0:
                answers: list[bool | None] = [None]
            else:
                if home not in self._split:
                    below_home = home + "/" if home else ""
                    self._split[home] = [p[len(below_home):].split("/") for p in sorted(self.present) if p.startswith(below_home)]
                hidden = [h[len(home) + 1:] if home else h for h in self.inventory["skipped"] if not home or h.startswith(home + "/")]
                hidden += [h for h in self.linked if not home]
                answers = [judge(vendor, p, self._split[home], hidden) for p in patterns]
            self._judged[rel] = {"dead": [p for p, a in zip(patterns, answers) if a is False],
                                 "matches": True if True in answers else None if None in answers or not answers else False}
        return self._judged[rel]

    def real(self, rel: str) -> str:
        return resolves_inside(self.root, rel) or rel

    def not_downloaded(self, rel: str) -> bool:
        """Inside a git submodule that is not there, so nobody can say whether `rel` exists."""
        return any(rel == s or rel.startswith(s + "/") for s in self.inventory["submodules"])

    def under(self, folder: str, *suffixes: str) -> list[str]:
        prefix = folder + "/"
        return sorted(p for p in self.present if p.startswith(prefix) and p.endswith(suffixes))

    def named(self, *names: str) -> list[str]:
        return sorted(p for n in dict.fromkeys(names) for p in self._by_name.get(n, ()))


def join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def chain(start: str) -> list[str]:
    """Folders from the project root ('') down to `start`."""
    parts = start.split("/") if start else []
    return ["/".join(parts[:i]) for i in range(len(parts) + 1)]


def below(rel: str, start: str, folders: list[str]) -> bool:
    """True when `rel` lives in a folder under `start` rather than on the root-to-start path."""
    home = posixpath.dirname(rel)
    return home not in folders and (not start or home.startswith(start + "/"))


def imports_of(files: Files, rel: str) -> list[tuple[int, str, str | None]]:
    """(line, written path, project-relative path or None when it points outside the project)."""
    prose, _ = split_code(strip_comments(files.text(rel), keep_lines=True))
    found = []
    for number, line in enumerate(prose, 1):
        for match in IMPORT.finditer(line):
            written = match.group(1).replace("\\ ", " ").rstrip(".,;:!?)]}\"'*_")
            if not written:
                continue
            if written.startswith(("/", "~")):
                found.append((number, written, None))
                continue
            target = posixpath.normpath(posixpath.join(posixpath.dirname(files.real(rel)), written))
            found.append((number, written, None if target.startswith("..") else target))
    return found


def expand(files: Files, rel: str, hops: int = CLAUDE_HOPS) -> list[str]:
    """`rel` followed by every file it pulls in with @path, depth first, each listed once."""
    order = [rel]

    def walk(current: str, left: int) -> None:
        for _, _, target in imports_of(files, current) if left else ():
            if target and target in files.present and target not in order:
                order.append(target)
                walk(target, left - 1)
    walk(rel, hops)
    return order


class View:
    """What one agent gets. `loads` is always in context, `later` only when relevant."""

    def __init__(self, agent: str, files: Files) -> None:
        self.agent, self.files = agent, files
        self.loads: list[dict[str, Any]] = []
        self.later: list[dict[str, str]] = []
        self.unread: list[dict[str, str]] = []
        self.uncertain: list[dict[str, str]] = []
        self.note = ""
        self.on_purpose: set[str] = set()  # not read because the file's own header says so, which is no mistake
        self.contents_known = True
        self.folders_known = True
        self.chain_bytes = 0  # Codex only: size of every file in its chain, the largest, and the last of them
        self.chain_largest = 0
        self.chain_end = ""
        self._real: set[str] = set()
        self._later: set[str] = set()

    def load(self, rel: str, via: str = "") -> None:
        real = self.files.real(rel)
        if real in self._real:
            return
        self._real.add(real)
        text = self.files.text(rel)
        if rel in self.files.issues:  # the agent may well read it; what it says, and what it imports, is not known
            self.contents_known = False
            self.doubt(rel, f"RepoMoor could not read it ({self.files.issues[rel]})")
        body = strip_comments(text) if self.agent == "claude" else text
        self.loads.append({"path": rel, "via": via, "lines": len(text.splitlines()),
                           "bytes": len(text.encode("utf-8")), "tokens": (len(body) + 3) // 4,
                           "resolves_to": real, "cut_off": False})

    def load_expanded(self, rel: str) -> None:
        first, *rest = expand(self.files, rel)
        self.load(first)
        for path in rest:
            self.load(path, f"imported by {rel}")
        if self.files.inventory["submodules"] and any(target and self.files.not_downloaded(target) for path in (first, *rest) for _, _, target in imports_of(self.files, path)):
            self.contents_known = False

    def has(self, rel: str) -> bool:
        return self.files.real(rel) in self._real

    def add_later(self, rel: str, when: str, rule: dict[str, Any] | None = None) -> None:
        """`rule` is the answer of Files.judge_rule for a file that loads by pattern."""
        if not self.has(rel) and self.files.real(rel) not in self._later:
            self._later.add(self.files.real(rel))
            self.later.append({"path": rel, "when": when, "resolves_to": self.files.real(rel), "matches_files": rule["matches"] if rule else None, "dead_patterns": rule["dead"] if rule else []})

    def add_later_expanded(self, rel: str, when: str) -> None:
        """Files in a subfolder bring their imports along when they load."""
        for path in expand(self.files, rel):
            self.add_later(path, when)

    def skip(self, rel: str, why: str, cause: str = "") -> None:
        """`cause` is the file responsible, when there is one."""
        if not self.has(rel) and self.files.real(rel) not in self._later:
            self.unread.append({"path": rel, "why": why, "cause": cause})

    def doubt(self, rel: str, why: str, at_start: bool = True) -> None:
        """`at_start` is False for a file that could only load later, so what loads at the start is still certain."""
        self.uncertain.append({"path": rel, "why": why, "at_start": at_start})

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.agent, "name": NAMES[self.agent], "docs": DOCS[self.agent], "note": self.note,
                "always": self.loads, "when_relevant": self.later, "not_read": self.unread, "uncertain": self.uncertain, "contents_known": self.contents_known, "folders_known": self.folders_known,
                "estimated_tokens": sum(x["tokens"] for x in self.loads)}


def _in_folder(rel: str) -> str:
    return "when working in " + (posixpath.dirname(rel) or ".") + "/"


def claude_view(files: Files, start: str) -> View:
    view, folders = View("claude", files), chain(start)
    blockers = [join(d, n) for d in folders for n in CLAUDE_FILES if join(d, n) in files.present]
    if blockers:
        for rel in blockers:
            view.load_expanded(rel)
    else:
        for folder in folders:
            for name in ("AGENTS.md", ".claude/AGENTS.md"):
                if join(folder, name) in files.present:
                    view.load_expanded(join(folder, name))
    for rel in files.claude_rules:
        home = ("/" + rel).split("/.claude/rules/")[0].strip("/")
        paths = frontmatter(files.text(rel))[0].get("paths")
        if home not in folders:
            if not start or home.startswith(start + "/"):
                view.add_later(rel, f"when working in {home}/")
        elif paths:
            view.add_later(rel, f"for files matching {paths}", files.judge_rule(rel, "claude", paths, home))
        else:
            view.load(rel)
    for rel in files.named("CLAUDE.md", "CLAUDE.local.md"):
        if below(rel, start, folders) and "/.claude/" not in "/" + rel:
            view.add_later_expanded(rel, _in_folder(rel))
    unclear = [] if blockers else [join(d, n) for d in folders for n in CLAUDE_FILES if join(d, n) in files.linked]
    for rel in files.named("AGENTS.md"):
        if unclear:  # that file may exist for Claude, which would hide every AGENTS.md
            view.doubt(rel, f"{unclear[0]} is a link that RepoMoor does not follow")
        if blockers:
            view.skip(rel, f"{blockers[0]} exists, so Claude Code reads that instead", blockers[0])
        elif below(rel, start, folders) and "/.claude/" not in "/" + rel:
            home = posixpath.dirname(rel)
            if any(join(home, n) in files.present for n in CLAUDE_FILES):
                view.skip(rel, f"{home}/ has its own CLAUDE.md file", next(join(home, n) for n in CLAUDE_FILES if join(home, n) in files.present))
            else:
                view.add_later_expanded(rel, _in_folder(rel))
    if not blockers and view.loads:
        view.note = "Reading AGENTS.md directly needs Claude Code 2.1.277 or later."
    return view


def codex_settings(files: Files) -> tuple[int, list[str]]:
    config = files.text(".codex/config.toml") if ".codex/config.toml" in files.present else ""
    size = re.search(r"(?m)^[ \t]*project_doc_max_bytes[ \t]*=[ \t]*([\d_]{1,12})", config)
    names = re.search(r"(?m)^[ \t]*project_doc_fallback_filenames[ \t]*=[ \t]*\[([^\]]{0,2000})\]", config)
    return (int(size.group(1).replace("_", "") or 0) if size else CODEX_LIMIT,
            re.findall(r"[\"']([^\"'/\\]+)[\"']", names.group(1)) if names else [])


def codex_view(files: Files, start: str) -> View:
    view, folders = View("codex", files), chain(start)
    limit, fallbacks = codex_settings(files)
    used = 0
    for folder in folders:
        candidates = [join(folder, n) for n in ("AGENTS.override.md", "AGENTS.md", *fallbacks) if join(folder, n) in files.present]
        chosen = next((c for c in candidates if files.text(c).strip() or c in files.issues), None)
        if chosen:
            size = len(files.text(chosen).encode("utf-8"))
            if used >= limit:
                view.skip(chosen, f"files before it already use up Codex's limit of {limit:,} bytes")
            else:
                view.load(chosen)
                if view.loads and view.loads[-1]["path"] == chosen:
                    view.loads[-1]["cut_off"] = used + size > limit
            used += size
            view.chain_largest = max(view.chain_largest, size)
            view.chain_end = chosen
        view.chain_bytes = used
        for other in candidates:
            if other != chosen:
                view.skip(other, f"{chosen} takes its place" if chosen else "the file is empty", chosen or "")
        for name in ("AGENTS.override.md", "AGENTS.md"):
            if join(folder, name) in files.linked:
                view.doubt(join(folder, "AGENTS.md"), f"{join(folder, name)} is a link that RepoMoor does not follow")
                break
    for rel in files.named("AGENTS.md", "AGENTS.override.md"):
        if below(rel, start, folders) and "/.claude/" not in "/" + rel:
            view.skip(rel, f"only read when Codex is started in {posixpath.dirname(rel)}/ or deeper")
    return view


def copilot_view(files: Files, start: str) -> View:
    view, folders = View("copilot", files), chain(start)
    for folder in folders:
        for name in (".github/copilot-instructions.md", "AGENTS.md", "CLAUDE.md", ".claude/CLAUDE.md"):
            if join(folder, name) in files.present:
                view.load_expanded(join(folder, name))
        if join(folder, "GEMINI.md") in files.present:
            view.load(join(folder, "GEMINI.md"))  # @ references are not expanded here
    for rel in files.under(".github/instructions", ".md"):
        if not rel.endswith(".instructions.md"):
            view.skip(rel, "the name must end in .instructions.md")
            continue
        meta = frontmatter(files.text(rel))[0]
        excluded = meta.get("excludeAgent", "")
        if excluded == "cloud-agent":  # the CLI follows this too
            view.on_purpose.add(rel)
            view.skip(rel, "its excludeAgent header keeps it from the CLI and the cloud agent")
            continue
        apply_to = meta.get("applyTo")
        if apply_to:
            # Until April 2026 GitHub's docs said "coding-agent". They do not say if that, or a list, still works.
            unclear = bool({"cloud-agent", "coding-agent"} & set(re.findall(r"[\w-]+", excluded)))
            if unclear:
                view.doubt(rel, 'GitHub documents excludeAgent: "cloud-agent" and does not say whether the form used here still works', at_start=False)
            view.add_later(rel, f"for files matching {apply_to}" + (", unless its excludeAgent header still works" if unclear else ""),
                           files.judge_rule(rel, "copilot", apply_to))
        else:
            view.skip(rel, "it has no applyTo pattern to match files against")
    for rel in files.named("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        if below(rel, start, folders) and "/.claude/" not in "/" + rel:
            (view.add_later if rel.endswith("GEMINI.md") else view.add_later_expanded)(rel, _in_folder(rel))
    view.note = "Copilot Chat in VS Code reads less: copilot-instructions.md, .github/instructions and AGENTS.md."
    return view


def cursor_view(files: Files, start: str) -> View:
    view, folders = View("cursor", files), chain(start)
    if "AGENTS.md" in files.present:
        view.load("AGENTS.md")
    for rel in files.named("AGENTS.md"):
        if rel != "AGENTS.md" and "/.claude/" not in "/" + rel:
            if posixpath.dirname(rel) in folders:
                view.load(rel)
            else:
                view.add_later(rel, _in_folder(rel))
    for rel in files.under(".cursor/rules", ".mdc", ".md"):
        if rel.endswith(".md"):
            view.skip(rel, "only its terminal version reads .md files here; rename it to .mdc")
            continue
        meta = frontmatter(files.text(rel))[0]
        if meta.get("alwaysApply", "").lower() == "true":
            view.load(rel)
        elif meta.get("globs"):
            view.add_later(rel, f"for files matching {meta['globs']}", files.judge_rule(rel, "cursor", meta["globs"]))
        elif meta.get("description"):
            view.add_later(rel, "when Cursor judges its description relevant")
        else:
            view.add_later(rel, "only when you @-mention it")
    if ".cursorrules" in files.present:
        view.skip(".cursorrules", "legacy format that Cursor's current docs no longer list")
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        if rel in files.present:
            view.skip(rel, "only Cursor's terminal version reads it, not the main window")
    view.note = "This is Cursor's main window. Its terminal version also reads CLAUDE.md, CLAUDE.local.md and .md files in .cursor/rules and .claude/rules."
    return view


def gemini_names(files: Files) -> list[str]:
    if ".gemini/settings.json" in files.present:
        data, _ = parse_json(files.text(".gemini/settings.json"))
        context = data.get("context") if isinstance(data, dict) else None
        names = context.get("fileName") if isinstance(context, dict) else None
        names = [names] if isinstance(names, str) else names
        if isinstance(names, list) and names and all(isinstance(n, str) for n in names):
            return names[:20]
    return ["GEMINI.md"]


def gemini_view(files: Files, start: str) -> View:
    view, folders = View("gemini", files), chain(start)
    names = gemini_names(files)
    for folder in folders:
        for name in names:
            if join(folder, name) in files.present:
                view.load_expanded(join(folder, name))
    for rel in files.named(*names):
        if below(rel, start, folders) and "/.claude/" not in "/" + rel:
            view.add_later_expanded(rel, _in_folder(rel))
    if "AGENTS.md" in files.present:
        view.skip("AGENTS.md", "Gemini CLI looks for " + ", ".join(names) + " unless context.fileName says otherwise")
    return view


def loading_state(result: dict[str, Any], view: dict[str, Any], path: str, present: set[str]) -> str:
    """One of STATES for `path` in one agent's view. `present` lists the project's files."""
    if not view["folders_known"] or any(path == x["path"] for x in view["uncertain"]):
        return "unknown"
    if any(path in (x["path"], x["resolves_to"]) for x in view["always"]):
        return "always"
    if any(path in (x["path"], x["resolves_to"]) for x in view["when_relevant"]):
        return "conditional"
    if not view["contents_known"]:
        return "unknown"  # a file RepoMoor could not read may import it
    if path in present:
        return "not_loaded"
    # Not seen is only the same as not there when everything was looked at.
    return "absent" if result["completeness"]["files_known"] else "unknown"


VIEWS = {"claude": claude_view, "codex": codex_view, "copilot": copilot_view, "cursor": cursor_view, "gemini": gemini_view}


def build_view(agent: str, files: Files, start: str) -> dict[str, Any]:
    """The agent's view as plain data. If a folder on the way to `start` was not fully listed, it may hold a
    file that hides the others, so nothing about this view is certain. Built once per agent and folder."""
    if (agent, start) in files.views:
        return files.views[agent, start]
    inventory = files.inventory
    whole = not (inventory["truncated"] or inventory["unlisted"])
    view = VIEWS[agent](files, start)
    for folder in chain(start):
        for place in (folder, *(join(folder, d) for d in (".claude", ".cursor", ".github", ".gemini", ".codex"))):
            exists = place == "" or place in inventory["dirs"]
            if place in inventory["linked"] or (exists and place not in inventory["listed"]) or (place == folder and not exists and not whole):
                view.folders_known = False
    files.views[agent, start] = view.as_dict()
    return files.views[agent, start]


def instruction_files(files: Files) -> list[str]:
    """Every file in the project that at least one supported agent might read."""
    return sorted({*files.named(*KNOWN_NAMES), *files.under(".cursor/rules", ".mdc", ".md"),
                   *files.under(".github/instructions", ".md"),
                   *files.claude_rules,
                   *(p for p in (".cursorrules", ".github/copilot-instructions.md") if p in files.present)})
