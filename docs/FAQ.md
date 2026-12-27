# Frequently asked questions

## Why does Claude Code ignore my AGENTS.md?

A `CLAUDE.md`, `.claude/CLAUDE.md` or `CLAUDE.local.md` exists in the working folder or above it. Claude Code then reads
those and skips `AGENTS.md`. Add the line `@AGENTS.md` to that file.
[More causes and details](AGENT_FILES.md#why-is-claude-code-ignoring-my-agentsmd).

## Should I use AGENTS.md or CLAUDE.md?

Use `AGENTS.md` for shared instructions if your team uses more than one agent. Add a `CLAUDE.md` only for
Claude-specific extras, and start it with `@AGENTS.md`.

## Does Gemini CLI read AGENTS.md?

Not by default. Add `{"context": {"fileName": ["AGENTS.md", "GEMINI.md"]}}` to `.gemini/settings.json`.

## How long should these files be?

Short. Anthropic suggests under 200 lines per file, and Codex stops at 32 KiB in total by default. Leave out what an agent
can learn by reading the code. Move rules that matter for a few files into scoped rules.

## Does RepoMoor lower my token usage?

Not by itself. It shows roughly how much text each agent loads every session, so you can decide what to cut. Those counts
are estimates (characters / 4), not measured usage, and RepoMoor makes no savings claims.

## Claude Code can audit instruction files too. Why use this?

`/doctor prompt-audit` in Claude Code asks the model to review your instructions, which is good at judging wording.
RepoMoor compares five agents with fixed rules, gives the same answer every time, uses no model and runs in CI. They work
well together.

## Why a skill and not an MCP server?

A skill loads only when you need it. An MCP server would add tool descriptions to your agent's context, for something you
run now and then.

## Will it change my files?

The check never writes. `repomoor starter --write` creates an `AGENTS.md` only when the project has no agent instructions.
`repomoor advise --apply` creates report files. Nothing overwrites an existing file.

## Does it look at my global settings?

No. It only reads inside the folder you choose. Personal and organisation-wide instructions also reach your agents, so the
real context can be larger than shown.

## A finding is wrong. What now?

Please [open an issue](https://github.com/karanzykx/repomoor/issues) with the line that caused it. False alarms are bugs.
To check only the agents you use, pass `--agents`.

## Is it safe for confidential work?

There are no network calls and no telemetry. The output contains file names and short pieces of your instruction files,
so review it before you share it. See the [safety model](SAFETY.md).

## What happened to the tool recommendations from version 0.1?

They moved to `repomoor advise`. Old command lines with `--apply`, `--doctor`, `--catalog` or `--answers` still work.
