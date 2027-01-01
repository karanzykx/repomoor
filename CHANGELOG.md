# Changelog

All notable changes are recorded here. RepoMoor is pre-1.0, so behaviour and output can change between minor versions.

## [Unreleased]

## [0.3.3] - 2027-01-01

- All loading rules were checked again on 2026-12-31. The links for Cursor and Codex point to the new addresses.
- Cursor's terminal version reads more files than its main window. RepoMoor shows the main window and now says so, instead of saying that Cursor's documentation does not list `CLAUDE.md`.
- **Fixed:** a Copilot file with `excludeAgent: "cloud-agent"` was shown as loaded. The CLI and the cloud agent skip it. With the older value `"coding-agent"`, or a list, the file is marked as not certain, because GitHub no longer documents those.
- **Fixed:** files in a git submodule that was not downloaded, as after a plain clone, were reported as missing. What is in such a folder is now treated as not known.
- RepoMoor has a logo: a paper boat resting on an anchor. Files and usage are in `docs/brand`.

## [0.3.2] - 2026-12-28

- Prepared for PyPI: a publishing workflow that is started by hand and needs no stored token, and links in the README that also work on the PyPI page. RepoMoor itself behaves as in 0.3.1.

## [0.3.1] - 2026-12-28

- The warning about folder instructions that Claude Code does not load now takes written pointers into account. If the instructions that do load tell agents to read those files, it is a note. If they name only some, the warning counts the rest.
- A folder that happens to be called `skills` is no longer left out of that warning.

## [0.3.0] - 2026-12-28

- **New: instruction contracts.** Declare in `.repomoor/contracts.json` which files each agent must receive, which files must exist and how much text may load at the start. `repomoor verify` checks them, with distinct exit statuses for failed, incomplete and nothing to verify. `compare` and the GitHub Action enforce the contracts from before a change, so a pull request cannot pass by editing the contract it breaks. See `docs/CONTRACTS.md`.
- **New: `repomoor coverage`** shows, folder by folder, what each agent loads at the start and which contracts hold there.
- **New:** `compare` lists every changed instruction file with the agents and folders that load it.
- **New: check a prediction against a real session.** `repomoor evidence` turns a log of Claude Code's `InstructionsLoaded` hook into a small file without personal data, and `verify --evidence` compares it with the prediction. See `docs/EVIDENCE.md`.
- **Changed:** when only the sum of several files is over Codex's size limit, the finding is a warning instead of an error, because Codex's own pages disagree on whether the limit is per file.
- **New warnings:** a `CLAUDE.md` that hides `AGENTS.md` files in subfolders from Claude Code, and rules whose patterns match no file. Only pattern syntax the vendor documents is judged.
- An `AGENTS.md` in a subfolder that a `CLAUDE.md` next to it links to is no longer shown as not read.
- **New:** `examples/context_regression.py` shows a change that passes its tests but breaks what the agents are told, and its repair.
- Files imported by a `CLAUDE.md` or `AGENTS.md` in a subfolder now count as loaded when the agent works there.
- **New: `repomoor compare BEFORE [AFTER]`.** Shows what a change does to agent instructions: which agents gain or lose files, the change in estimated tokens, new problems and fixed ones. Older problems are left out.
- Comparisons match findings by what they are about, never by their wording, so problems whose names differ only in a number stay apart. An existing problem that grows a lot is reported as worse, and agents are matched by name.
- Each agent's files now have a loading state: `always`, `conditional`, `not_loaded`, `absent` or `unknown`. Whatever a scan could not settle is listed as not verified instead of deleted or fixed.
- JSON results gained `completeness`, and findings gained `subject`, `scope` and `measure`. No field was removed.
- A Codex instruction file that starts after the size limit is used up is now shown as not loaded.
- **GitHub Action:** on pull requests it now reports only what the change makes worse or better, so a project with old findings can start using it. Set `compare: "false"` to check everything. It runs RepoMoor once, names the version it compared with, checks its inputs, and has a `mode` output. `missing-base: fail` fails the job when there is nothing to compare with.
- **Fixed:** a very large or deliberately hostile instruction file could make the check take minutes. It now stays fast.

## [0.2.0] - 2026-12-27

RepoMoor now answers one question first: what does each AI coding agent actually read in this repository, and is it still true?

- **New default command.** `repomoor [PATH]` shows the instruction files that Claude Code, Codex, GitHub Copilot, Cursor and Gemini CLI load at the start, load later, or never read. The rules come from each vendor's documentation, linked in `docs/AGENT_FILES.md`.
- **Findings with fixes**, such as a `CLAUDE.md` that hides `AGENTS.md`, instructions over Codex's size limit, rule files that never load, duplicated text, broken imports, and paths, scripts or make targets that no longer exist.
- `--agents`, `--from` for monorepos, `--strict` for CI, `--json`, `--github` and `--verbose`.
- **Skill and plugin**, so a coding agent can run the check and propose fixes. **GitHub Action** that annotates the lines at fault.
- `repomoor starter` drafts a short `AGENTS.md` from commands the project defines.
- **Changed:** the questionnaire about extra tools moved to `repomoor advise`. Command lines with `--apply`, `--integrate`, `--doctor`, `--catalog`, `--answers`, `--non-interactive` or a scan limit still reach it. `--json` on its own now prints the new check.
- **Fixed:** one very large folder could use up the scan limit, so projects next to it were missed. Folders are now scanned level by level.

## [0.1.0] - 2026-11-24

First public preview.

- Scans a blank or existing repository by file names and bounded manifest reads. It never runs project code, never reads global or user settings and never follows symlinks.
- Asks a few numbered questions, or reads them from `--answers FILE` for repeatable runs. Every answer records where it came from.
- Recommends a minimal AI coding setup. Each recommended, optional or skipped tool has a stable reason code and the evidence that triggered it.
- Detects existing agent rules and settings, at the root and in subfolders, for Claude Code, Cursor, Copilot, Windsurf, Cline, Roo Code, Continue, Gemini CLI, Junie and Kiro.
- `--apply` creates report files in `.repomoor/` and never overwrites anything. `--integrate` adds a minimal `AGENTS.md` or `CLAUDE.md` only when no rules exist anywhere in the project.
- `--doctor` is a read-only health check; `--catalog` lists the 19 researched tools; `--json` prints machine-readable output.
- File writes walk the path with directory file descriptors on Linux and macOS, so a folder swapped for a symlink cannot redirect a write. Windows uses a simpler fallback.
- Oversized, deeply nested or malformed manifests are reported instead of crashing the scan, and directory walking has limits (`--max-files`, `--max-depth`, `--max-dirs`).
- Standard library only. Python 3.10 or newer.
