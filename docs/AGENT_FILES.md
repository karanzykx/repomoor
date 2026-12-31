# Which instruction files does each AI coding agent read?

**Short answer:** Codex, Cursor and GitHub Copilot read `AGENTS.md`. Claude Code reads `AGENTS.md` only when there is no
`CLAUDE.md`. Gemini CLI reads `GEMINI.md` unless you configure another name. No single file reaches all five by default.

Rules last checked against each vendor's documentation on **2026-12-31**. To see the result for your own repository, run
[RepoMoor](https://github.com/karanzykx/repomoor).

| File in your repository | Claude Code | Codex | GitHub Copilot (CLI, cloud agent) | Cursor | Gemini CLI |
|---|---|---|---|---|---|
| `AGENTS.md` | Only if no `CLAUDE.md` exists | Yes | Yes | Yes | Only if configured |
| `CLAUDE.md` | Yes | No | Yes | Only its terminal version | No |
| `CLAUDE.local.md` | Yes | No | No | Only its terminal version, unless git ignores the file | No |
| `GEMINI.md` | No | No | Yes | No | Yes |
| `AGENTS.override.md` | No | Yes, instead of `AGENTS.md` | No | No | No |
| `.github/copilot-instructions.md` | No | No | Yes | No | No |
| `.github/instructions/*.instructions.md` | No | No | When `applyTo` matches | No | No |
| `.claude/rules/*.md` | Yes, or when `paths` matches | No | No | Only its terminal version | No |
| `.cursor/rules/*.mdc` | No | No | No | Depends on the rule type | No |
| `.cursor/rules/*.md` | No | No | No | Only its terminal version | No |

Cursor's documentation has moved to docs.grok.com and now calls the product Grok Build. This page keeps the name Cursor.

## Why is Claude Code ignoring my AGENTS.md?

Usually because a `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` exists in the working folder or above it. By
default Claude Code then loads those files and not `AGENTS.md`, including the ones in subfolders. A sentence such as
"see AGENTS.md" does not load the file. Claude sees it only if it decides to open it. Fix it with an import:

```md
@AGENTS.md
```

Put that line in `CLAUDE.md`, outside backticks and code blocks. In `.claude/CLAUDE.md` write `@../AGENTS.md`, because
imports are relative to the file that contains them.

Two more causes: reading `AGENTS.md` directly needs Claude Code 2.1.277 or later, and the **Project instructions**
setting in `/config` can change what is read. Its value `claude-md-and-agents-md` loads both files. Each person, or
their organisation, has to choose it, because Claude Code ignores this setting in a project's own settings files.

A personal `CLAUDE.local.md` also counts, so one person's private notes can hide the team's `AGENTS.md` on that
person's machine only.

## How do I use one file for every agent?

1. Keep the shared instructions in `AGENTS.md`.
2. If you need a `CLAUDE.md`, make its first line `@AGENTS.md`. If you do not, leave it out.
   With a `CLAUDE.md` in the root, every subfolder that has its own `AGENTS.md` needs a `CLAUDE.md` with that line too.
3. If your team uses Gemini CLI, add `.gemini/settings.json`:

   ```json
   { "context": { "fileName": ["AGENTS.md", "GEMINI.md"] } }
   ```

Do not keep two copies of the same text. They drift apart, and Copilot and Cursor's terminal version read both.

## Details per agent

### Claude Code

- Loads `CLAUDE.md` and `CLAUDE.local.md` from the starting folder and every folder above it. Those in subfolders load when Claude works there.
- `@path` imports are expanded up to four hops deep, so they do not save context.
- Rules in `.claude/rules/` load at the start, unless a `paths` header limits them to matching files.
- Anthropic suggests keeping each file under 200 lines.
- Source: <https://code.claude.com/docs/en/memory>

### Codex

- Walks from the project root down to the folder it was started in. It takes at most one file per folder: `AGENTS.override.md`, then `AGENTS.md`, then any configured fallback names.
- Does not read `AGENTS.md` files below the starting folder.
- Stops at 32 KiB by default (`project_doc_max_bytes`). The guide linked below applies the limit to all files together, while the [settings page](https://learn.chatgpt.com/docs/config-file/config-advanced) describes it per file. RepoMoor reports an error if one file is over it and a warning if only the sum is.
- Source: <https://learn.chatgpt.com/docs/agent-configuration/agents-md>, before at <https://developers.openai.com/codex/guides/agents-md>

### GitHub Copilot

- The CLI and the cloud agent read `.github/copilot-instructions.md`, `AGENTS.md`, `CLAUDE.md` and `GEMINI.md`, and combine them.
- Files in `.github/instructions/` must end in `.instructions.md`. Their `applyTo` pattern decides when they apply. With `excludeAgent: "cloud-agent"` in the header, the CLI and the cloud agent skip the file. Until April 2026 the value was `"coding-agent"`, and many projects still use it. GitHub does not say whether it still works, so RepoMoor marks those files as not certain. Change it to `"cloud-agent"` to be sure.
- Other Copilot features read less. Chat in VS Code, for example, reads `copilot-instructions.md`, path instructions and `AGENTS.md`. GitHub keeps a [support table](https://docs.github.com/en/copilot/reference/custom-instructions-support).
- Source: <https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions>

### Cursor

The main window (the docs call it Agents Window) and the terminal version read different files.

Main window:

- Reads `AGENTS.md` in the root, and in subfolders when it works there.
- Reads `.cursor/rules/*.mdc`. The header decides when: `alwaysApply: true`, `globs`, `description`, or only when you @-mention the rule.
- Ignores plain `.md` files in `.cursor/rules`.
- Source: <https://docs.grok.com/build/agents-window/rules>, before at <https://cursor.com/docs/rules>

Terminal version:

- Reads `AGENTS.md`, `CLAUDE.md` and `CLAUDE.local.md` in every folder from the root of the repository down to the one it was started in. Files that git ignores are left out.
- Reads every `.md` file directly in `.grok/rules`, `.cursor/rules` and `.claude/rules` in every session. In the last two, it doesn't apply headers such as `globs` or `paths`, so a rule meant for a few files is always there.
- Reads `.mdc` files directly in `.cursor/rules`: in full with `alwaysApply: true`, and as a pointer to the file with `globs` or a `description`.
- Source: <https://docs.grok.com/build/features/project-rules>

### Gemini CLI

- Reads `GEMINI.md` in the workspace and its parent folders, and in subfolders when a tool touches files there.
- `context.fileName` in `.gemini/settings.json` changes the name or lists several.
- Google replaced it with Antigravity CLI for its unpaid tier and for Google One users on 18 June 2026, [its documentation says](https://geminicli.com/docs/cli/gemini-md/). This page does not cover Antigravity CLI.
- Source: <https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/gemini-md.md>

## How common are these problems?

On 2026-12-27 we ran RepoMoor on the file lists and instruction files of 65 well-known open source repositories. 56 had
instructions that at least one agent loads at the start. Of those 56:

- 53 gave Gemini CLI nothing at the start.
- 9 gave Codex nothing at the start, and 9 gave Cursor nothing.
- 2 had an `AGENTS.md` over Codex's 32 KiB default: `vercel/next.js` (33,882 bytes) and `modelcontextprotocol/servers` (58,434 bytes).
- 8 had a root `CLAUDE.md` and `AGENTS.md` files in subfolders without a `CLAUDE.md` next to them. By the documented rules, Claude Code does not load those by itself. In 4 of the 8, the root instructions tell agents to read the folder files, so an agent may open them.
- The median for Claude Code was about 2,400 tokens per session (estimated as characters / 4).

This is a hand-picked sample, not a survey, and the repositories may have changed since. Not every project means to support every agent.

## What RepoMoor reports

| Code | Level | Meaning |
|---|---|---|
| `agents-md-hidden` | warning | A CLAUDE.md file makes Claude Code skip AGENTS.md |
| `nested-agents-md-hidden` | warning or note | Because of a CLAUDE.md file, Claude Code does not load AGENTS.md files in subfolders by itself. A note if the instructions it does load tell agents to read all of them |
| `duplicate-instructions` | warning | AGENTS.md and CLAUDE.md hold separate copies of the same text |
| `override-hides-agents-md` | warning | AGENTS.override.md makes Codex skip AGENTS.md in that folder |
| `instructions-lost` | warning | Only in comparisons: an agent stopped loading a file that still exists |
| `rule-matches-nothing` | warning | A rule loads only for certain files, and none of its patterns matches a file |
| `rule-never-loads` | warning | A rule file's name or header keeps it from loading |
| `name-case` | warning | Wrong upper or lower case, which matters on Linux |
| `over-codex-limit` | error or warning | The instructions exceed Codex's size limit |
| `broken-import` | error | An `@import` points to a missing file |
| `missing-script` | error | A documented npm, pnpm, yarn or bun script does not exist |
| `missing-make-target` | error | A documented make target does not exist |
| `missing-path` | warning | A path in the text does not exist |
| `wrong-package-manager` | warning | Install instructions disagree with the lockfile |
| `unreadable` | warning | The file is too large, or is a link that leaves the project |
| `agent-reads-nothing` | note | This agent reads none of the files. A warning if you name the agent with `--agents` |
| `long-always-loaded` | note | Over 200 lines in every Claude Code session |

## Limits

- Only files inside the project are considered. Personal, global and organisation-wide instructions also reach agents, and RepoMoor never looks at them.
- For Cursor, it shows what the main window loads, not the terminal version.
- It follows the documented defaults. A user's own settings can change what loads.
- Path checks skip anything uncertain, such as ignored files, git submodules that were not downloaded, placeholders, and lines about files to create or avoid. No finding does not prove that every statement is true.

Found a rule that changed? Please [open an issue](https://github.com/karanzykx/repomoor/issues) with a link to the vendor's page.
