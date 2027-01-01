<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/karanzykx/repomoor/main/docs/brand/logo-dark.svg">
    <img alt="RepoMoor" src="https://raw.githubusercontent.com/karanzykx/repomoor/main/docs/brand/logo-light.png" height="72">
  </picture>
</h1>

**Regression tests for the instructions your AI coding agents depend on.**

[![CI](https://github.com/karanzykx/repomoor/actions/workflows/ci.yml/badge.svg)](https://github.com/karanzykx/repomoor/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/karanzykx/repomoor?label=release)](https://github.com/karanzykx/repomoor/releases/latest)
[![PyPI](https://img.shields.io/pypi/v/repomoor)](https://pypi.org/project/repomoor/)
![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/karanzykx/repomoor/blob/main/LICENSE)

Your team wrote down how to work in this repository. Then someone adds a three-line `CLAUDE.md`, and Claude Code silently
stops reading your `AGENTS.md`. The code compiles, the tests pass, and nobody gets an error. The agent just starts to
ignore your rules.

That is a context regression: a change to the repository that changes what your agents are told. RepoMoor finds it in the pull
request that causes it. It works for Claude Code, Codex, GitHub Copilot, Cursor and Gemini CLI, runs offline, needs no API key
and never edits your files.

## Example

A pull request adds two reasonable-looking files. The project's own tests still pass. RepoMoor reports:

```text
Contracts

  Stable: 2   Broken: 3   Fixed: 0   Already failing: 0   Unknown: 0

  BROKE shared-engineering-rules  claude
        Claude Code does not load AGENTS.md: CLAUDE.md exists, so Claude Code reads that instead.
  BROKE database-guidance  codex  packages/db
        Codex does not load packages/db/AGENTS.md: packages/db/AGENTS.override.md takes its place.
  BROKE claude-context-budget  claude (warning)
        Claude Code loads about 1,975 tokens at the start. The budget is 1,500.
        Before: about 35. After: about 1,975. Budget: 1,500 estimated tokens.
```

This is real output. Reproduce it, and the repair, from a clone with `python3 examples/context_regression.py`.

It also happens in practice. Replaying a [large refactor in cal.com](https://github.com/calcom/cal.com/commit/ab21c7f805a089fa3a11ffd61c4a9aecc349c16c),
RepoMoor reports a path that its `AGENTS.md` still names after the file was deleted.

## How it works

1. **Predict.** RepoMoor reads your files and applies each vendor's [documented loading rules](https://github.com/karanzykx/repomoor/blob/main/docs/AGENT_FILES.md) to work out what each agent receives.
2. **Declare.** You list what you rely on in a small [contract file](https://github.com/karanzykx/repomoor/blob/main/docs/CONTRACTS.md). This is optional.
3. **Compare.** On each pull request it compares both versions and reports only what the change breaks, worsens or fixes.

## Run it

With [uv](https://docs.astral.sh/uv/), without installing anything permanently:

```bash
uvx repomoor .
```

Or install it with pip:

```bash
pip install repomoor
repomoor .
```

Or run it from a clone, with plain Python 3.10 or newer:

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
[`skills/check-agent-instructions`](https://github.com/karanzykx/repomoor/tree/main/skills/check-agent-instructions) into your agent's skills folder, or use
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
      - uses: karanzykx/repomoor@v0.3.3
        with:
          agents: claude,codex   # optional: only the agents your team uses
```

If the version before the change is not available, the Action lists every problem and says that nothing was compared.
Set `missing-base: fail` to fail the job instead.

## Contracts

```json
{
  "schema_version": 1,
  "contracts": [
    { "id": "shared-rules", "kind": "instruction_loaded", "agents": ["claude", "codex"], "path": "AGENTS.md", "required_state": "always" },
    { "id": "claude-budget", "kind": "max_startup_tokens", "agents": ["claude"], "maximum": 5000, "severity": "warning" }
  ]
}
```

Save this as `.repomoor/contracts.json` and run `repomoor verify . --strict`. In pull requests the contracts from before the change are
enforced, so a change cannot pass by editing the contract it breaks. [Full description](https://github.com/karanzykx/repomoor/blob/main/docs/CONTRACTS.md).

## What it finds without contracts

| Problem | Example |
|---|---|
| Hidden instructions | `CLAUDE.md` or a personal `CLAUDE.local.md` makes Claude Code skip `AGENTS.md` |
| Hidden folder instructions | With a root `CLAUDE.md`, Claude Code does not load `AGENTS.md` files in subfolders by itself either |
| Agents that get nothing | Gemini CLI does not read `AGENTS.md` unless you configure it |
| Cut-off instructions | Codex stops at 32 KiB by default |
| Rules that never load | A `.md` file in `.cursor/rules`, a Copilot file without `applyTo`, or patterns that match no file |
| Copies that will drift | The same text in `AGENTS.md` and `CLAUDE.md` |
| Stale facts | Paths, npm scripts and make targets that no longer exist, with a hint if the file moved |

Each finding has a stable code and most have a concrete fix. The full list, and the loading rules with a link to each vendor's
documentation, are in **[Which instruction files does each AI coding agent read?](https://github.com/karanzykx/repomoor/blob/main/docs/AGENT_FILES.md)**

It is meant to stay quiet when unsure. In a test on 65 well-known repositories, 53 of the 56 with root-level instructions
gave Gemini CLI nothing at the start, and 9 gave Codex nothing.
[Details and limits of that test](https://github.com/karanzykx/repomoor/blob/main/docs/AGENT_FILES.md#how-common-are-these-problems).

## Options

| Command | Does |
|---|---|
| `repomoor [PATH]` | Shows what each agent reads, and the findings |
| `--agents claude,codex` | Checks only these agents |
| `--from packages/api` | Shows what loads when an agent starts in a subfolder of a monorepo |
| `--strict` | Exits with 1 on errors or warnings, for CI |
| `--json`, `--github`, `--verbose` | Machine-readable output, GitHub annotations, full lists |
| `repomoor verify [PATH]` | Checks the project's contracts |
| `repomoor coverage [PATH]` | Shows what each agent loads in every folder with instructions, for monorepos |
| `repomoor compare BEFORE [AFTER]` | Shows what changed for each agent between two copies of a project |
| `repomoor evidence LOG [PATH]` | Turns a Claude Code hook log into an evidence file for `verify --evidence` |
| `repomoor starter [PATH]` | Prints a short `AGENTS.md` draft from commands your project defines. `--write` creates it only if no agent instructions exist |
| `repomoor advise [PATH]` | The questionnaire from version 0.1 about optional extra tools. See the [operator guide](https://github.com/karanzykx/repomoor/blob/main/docs/OPERATOR_GUIDE.md) |

If you run it from a clone, replace `repomoor` with `python3 repomoor.py`.

## Why the starter draft is so short

[One study](https://arxiv.org/abs/2602.11988) found that repository context files tended to lower task success and raised
inference cost by over 20%. So RepoMoor does not write an architecture overview for you. It lists the commands it can
prove and leaves room for the rules only you know.

## What it cannot tell you

- **Whether an agent really loaded a file, on its own.** Results are predictions from documentation. RepoMoor runs no agent, and personal settings can change what loads. For Claude Code you can [record a session](https://github.com/karanzykx/repomoor/blob/main/docs/EVIDENCE.md) and check the prediction against it.
- **Whether an agent follows the instructions**, or whether the code it writes is right.
- **The exact token count.** Counts are estimates (characters / 4).

## Safety

- Reads names, manifests and instruction files inside the folder you choose. It never looks at your home folder or global settings.
- Never runs project code, package scripts, hooks or MCP servers.
- Never follows a link out of the project, and never overwrites a file.

More in the [safety model](https://github.com/karanzykx/repomoor/blob/main/docs/SAFETY.md).

## Documentation

[Contracts](https://github.com/karanzykx/repomoor/blob/main/docs/CONTRACTS.md) · [Evidence](https://github.com/karanzykx/repomoor/blob/main/docs/EVIDENCE.md) · [Agent file reference](https://github.com/karanzykx/repomoor/blob/main/docs/AGENT_FILES.md) · [FAQ](https://github.com/karanzykx/repomoor/blob/main/docs/FAQ.md) · [Architecture](https://github.com/karanzykx/repomoor/blob/main/docs/ARCHITECTURE.md) ·
[Safety model](https://github.com/karanzykx/repomoor/blob/main/docs/SAFETY.md) · [Operator guide](https://github.com/karanzykx/repomoor/blob/main/docs/OPERATOR_GUIDE.md) · [Roadmap](https://github.com/karanzykx/repomoor/blob/main/docs/ROADMAP.md) · [Changelog](https://github.com/karanzykx/repomoor/blob/main/CHANGELOG.md)

## Contributing and license

A wrong or outdated loading rule is the most useful bug report: please include a link to the vendor's documentation. See
[CONTRIBUTING.md](https://github.com/karanzykx/repomoor/blob/main/CONTRIBUTING.md), [SECURITY.md](https://github.com/karanzykx/repomoor/blob/main/SECURITY.md) and [LICENSE](https://github.com/karanzykx/repomoor/blob/main/LICENSE) (MIT). Run the tests with
`python3 -m unittest discover -s tests -v`.

RepoMoor is an independent project. It is not affiliated with or endorsed by Anthropic, Anysphere (Cursor), GitHub, Google,
OpenAI, or any other tool vendor or project named here. Product names are trademarks of their owners and are used only to
name the files RepoMoor detects.

Made by [Karan Pandya](https://karanpandya.in), who also makes [Wisp](https://github.com/karanzykx/wisp).
