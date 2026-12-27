# RepoMoor ⚓

**See which instruction files each AI coding agent really reads in your repository, and which ones are ignored, broken or out of date.**

[![CI](https://github.com/karanzykx/repomoor/actions/workflows/ci.yml/badge.svg)](https://github.com/karanzykx/repomoor/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/karanzykx/repomoor?label=release)](https://github.com/karanzykx/repomoor/releases/latest)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

You wrote an `AGENTS.md`. Then someone added a small `CLAUDE.md`, and Claude Code silently stopped reading your `AGENTS.md`.
Gemini CLI never read it at all. Nobody got an error.

RepoMoor shows this for Claude Code, Codex, GitHub Copilot, Cursor and Gemini CLI. It is one read-only command: no
network calls, no API keys, no dependencies, and it never edits your files.

## Example

A repository with a good `AGENTS.md` and a three-line `CLAUDE.md` that says "see AGENTS.md":

```text
$ repomoor . --agents claude,codex

Claude Code: about 21 tokens every session
  + CLAUDE.md  3 lines
  x AGENTS.md  not read: CLAUDE.md exists, so Claude Code reads that instead

Codex: about 90 tokens every session
  + AGENTS.md  21 lines

Findings

  WARN  CLAUDE.md  Claude Code does not load AGENTS.md, because CLAUDE.md exists. CLAUDE.md
        mentions AGENTS.md in words, so Claude sees it only if it decides to open the file.  [agents-md-hidden]
        Fix: Add the line @AGENTS.md to CLAUDE.md
```

`+` is loaded every session, `~` is loaded later when relevant, `x` is not read.

## Run it

With [uv](https://docs.astral.sh/uv/), without installing anything permanently:

```bash
uvx --from git+https://github.com/karanzykx/repomoor repomoor .
```

Or with plain Python 3.10 or newer:

```bash
git clone https://github.com/karanzykx/repomoor.git
python3 repomoor/repomoor.py /path/to/your-project
```

### As a skill, inside your coding agent

The skill lets you say "check my agent instructions". Your agent runs the check, explains the result and proposes fixes
for you to approve. The checker is bundled with it.

Claude Code:

```text
/plugin marketplace add karanzykx/repomoor
/plugin install repomoor@repomoor
```

Other agents that support [Agent Skills](https://agentskills.io): copy the folder
[`skills/check-agent-instructions`](skills/check-agent-instructions) into your agent's skills folder, or use
`npx skills add karanzykx/repomoor`.

### In GitHub Actions

On a pull request, it warns when the change hides, breaks or outdates instructions, for example when someone adds a
`CLAUDE.md` that hides `AGENTS.md`, or renames a file your instructions mention. Problems that were already there do not
fail the job.

```yaml
on: pull_request
jobs:
  agent-instructions:
    runs-on: ubuntu-latest
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v7
      - uses: karanzykx/repomoor@v0.3.0
        with:
          agents: claude,codex   # optional: only the agents your team uses
```

```text
Claude Code: about 16 -> 3 tokens every session (-13)
  x AGENTS.md  no longer loaded: CLAUDE.md exists, so Claude Code reads that instead
  + CLAUDE.md  now loaded every session
```

If the version before the change is not available, the Action lists every problem and says that nothing was compared.
Set `missing-base: fail` to fail the job instead.

## What it finds

| Problem | Example |
|---|---|
| Hidden instructions | `CLAUDE.md` or a personal `CLAUDE.local.md` makes Claude Code skip `AGENTS.md` |
| Agents that get nothing | Gemini CLI does not read `AGENTS.md` unless you configure it |
| Cut-off instructions | Codex stops at 32 KiB by default |
| Rules that never load | A `.md` file in `.cursor/rules`, or a Copilot file without `applyTo` |
| Copies that will drift | The same text in `AGENTS.md` and `CLAUDE.md` |
| Stale facts | Paths, npm scripts and make targets that no longer exist, with a hint if the file moved |

Each finding has a stable code and most have a concrete fix. The full list, and the loading rules with a link to each vendor's
documentation, are in **[Which instruction files does each AI coding agent read?](docs/AGENT_FILES.md)**

It is meant to stay quiet when unsure. In a test on 65 well-known repositories, 53 of the 56 with root-level instructions
gave Gemini CLI nothing at the start, and 9 gave Codex nothing.
[Details and limits of that test](docs/AGENT_FILES.md#how-common-are-these-problems).

## Options

| Command | Does |
|---|---|
| `repomoor [PATH]` | Shows what each agent reads, and the findings |
| `--agents claude,codex` | Checks only these agents |
| `--from packages/api` | Shows what loads when an agent starts in a subfolder of a monorepo |
| `--strict` | Exits with 1 on errors or warnings, for CI |
| `--json`, `--github`, `--verbose` | Machine-readable output, GitHub annotations, full lists |
| `repomoor compare BEFORE [AFTER]` | Shows what changed for each agent between two copies of a project |
| `repomoor starter [PATH]` | Prints a short `AGENTS.md` draft from commands your project defines. `--write` creates it only if no agent instructions exist |
| `repomoor advise [PATH]` | The questionnaire from version 0.1 about optional extra tools. See the [operator guide](docs/OPERATOR_GUIDE.md) |

If you run it from a clone, replace `repomoor` with `python3 repomoor.py`.

## Why the starter draft is so short

[One study](https://arxiv.org/abs/2602.11988) found that repository context files tended to lower task success and raised
inference cost by over 20%. So RepoMoor does not write an architecture overview for you. It lists the commands it can
prove and leaves room for the rules only you know.

## Safety

- Reads names, manifests and instruction files inside the folder you choose. It never looks at your home folder or global settings.
- Never runs project code, package scripts, hooks or MCP servers.
- Never follows a link out of the project, and never overwrites a file.
- Token counts are estimates (characters / 4), not measured usage.

More in the [safety model](docs/SAFETY.md).

## Documentation

[Agent file reference](docs/AGENT_FILES.md) · [FAQ](docs/FAQ.md) · [Architecture](docs/ARCHITECTURE.md) ·
[Safety model](docs/SAFETY.md) · [Operator guide](docs/OPERATOR_GUIDE.md) · [Roadmap](docs/ROADMAP.md) · [Changelog](CHANGELOG.md)

## Contributing and license

A wrong or outdated loading rule is the most useful bug report: please include a link to the vendor's documentation. See
[CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and [LICENSE](LICENSE) (MIT). Run the tests with
`python3 -m unittest discover -s tests -v`.

RepoMoor is an independent project. It is not affiliated with or endorsed by Anthropic, Anysphere (Cursor), GitHub, Google,
OpenAI, or any other tool vendor or project named here. Product names are trademarks of their owners and are used only to
name the files RepoMoor detects.
