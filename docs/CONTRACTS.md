# Instruction contracts

A contract writes down what your team relies on its coding agents receiving. RepoMoor checks it in every pull request,
so a change that breaks it is caught before it is merged.

Contracts are about delivery. A contract that holds means the text should reach the agent. It does not mean the agent
follows it, or that the code it writes is correct.

## Example

`.repomoor/contracts.json`:

```json
{
  "schema_version": 1,
  "contracts": [
    {
      "id": "shared-engineering-rules",
      "kind": "instruction_loaded",
      "agents": ["claude", "codex"],
      "path": "AGENTS.md",
      "required_state": "always"
    },
    {
      "id": "database-guidance",
      "kind": "instruction_loaded",
      "agents": ["codex"],
      "scope": "packages/db",
      "path": "packages/db/AGENTS.md",
      "required_state": "always"
    },
    { "id": "security-guidelines", "kind": "file_exists", "path": "docs/security-guidelines.md" },
    { "id": "claude-context-budget", "kind": "max_startup_tokens", "agents": ["claude"], "maximum": 5000, "severity": "warning" }
  ]
}
```

```bash
repomoor verify . --strict
```

If your `.gitignore` lists `.repomoor/`, replace that line with `.repomoor/*` and add `!.repomoor/contracts.json`.

## Fields

| Field | Used by | Meaning |
|---|---|---|
| `id` | all | Unique name: lowercase letters, digits and hyphens |
| `kind` | all | `instruction_loaded`, `file_exists` or `max_startup_tokens` |
| `path` | the first two | File inside the project, with exact upper and lower case |
| `agents` | the first and last | `claude`, `codex`, `copilot`, `cursor`, `gemini` |
| `scope` | the first and last, optional | Folder the agent is started in. Default `"."`, the project root |
| `required_state` | `instruction_loaded` | `always`: in every session. `conditional`: at least when it is relevant |
| `maximum` | `max_startup_tokens` | Budget for the text loaded at the start, in estimated tokens (characters / 4), not billed tokens |
| `severity` | all, optional | `error` (default) or `warning`. It changes the label. Both fail a `--strict` run |

The file is plain data: no commands, no variables, no plugins. An unknown field, a repeated id or key, or any other mistake
is an error, and then nothing is verified. A contract that is silently skipped would look like one that holds.

## Results

Every contract gives `pass`, `fail` or `unknown` for each agent. **Unknown is not a pass.** It means the files do not settle
it, for example because the project is larger than the scan limits or a link leaves the project.

`evidence_level` says what a result is based on:

- `predicted`: worked out from the project's files and the vendor's [documented loading rules](AGENT_FILES.md). No agent was run.
- `observed`: whether a file exists, read directly from the project; or what an agent reported in an [evidence file](EVIDENCE.md).
- `synthetic`: from an evidence file that says it was made up for a test.
- `unavailable`: there is no answer.

| `reason_code` | Meaning |
|---|---|
| `loaded` | The file loads as required |
| `only-when-relevant` | It loads, but not every session as required |
| `not-loaded` | It exists, but this agent does not load it |
| `matches-no-file` | It loads only for files that match its patterns, and none does |
| `cut-off` | It starts to load, but its end falls beyond the agent's size limit |
| `file-missing`, `file-present` | Whether the file exists |
| `scope-missing` | The folder in `scope` does not exist |
| `within-budget`, `over-budget` | Estimated startup text against the budget |
| `not-settled` | Unknown |
| `reported`, `not-reported`, `evidence-disagrees` | Only with an [evidence file](EVIDENCE.md): the agent reported the file, a complete capture lacks it, or the report contradicts a predicted failure |

| Exit status of `verify` | When |
|---|---|
| 0 | Every contract holds, or `--strict` was not given |
| 1 | A contract failed |
| 2 | Wrong usage, or the contract file is not usable (with or without `--strict`) |
| 3 | Nothing failed, but something could not be verified |
| 4 | There was nothing to verify |

## In pull requests

`repomoor compare BEFORE AFTER` and the GitHub Action check contracts on both versions.

**The contracts from before the change are the ones enforced.** A pull request cannot pass by deleting, softening or breaking the
contract it violates. Edits to the contracts are listed in the report, and marked when they ask for less than before. New or
stricter contracts are checked as well, on the new version only.

This has one consequence: to relax a contract and rely on that in code, change the contract in its own pull request first.

| `change` | Meaning | Fails a strict run |
|---|---|---|
| `stable`, `resolved`, `new-passing` | Holds now | no |
| `regression` | Held before, fails now | yes |
| `worsened` | A budget that was already exceeded grew by at least 10% and 100 tokens | yes |
| `existing-failure` | Failed before and still does | no |
| `new-failing` | Added or changed in this change, and fails | yes |
| `failing-unverified-before` | Fails now, and the earlier version could not be verified | yes |
| `incomplete` | Could not be verified now | yes, with status 3 |

If the contract file from before the change is not usable, there is nothing to enforce, and the result is incomplete.

The report also lists every instruction file the change touches, with the agents and folders that load it. That follows from the
loading rules. It does not judge what the new wording means for a task.

## Folder by folder

`repomoor coverage` shows what each agent loads at the start in the project root, in every folder a contract names, and in every folder
with instructions of its own (at most 60, or more if contracts name more). It does not give a score.

## Try it

```bash
python3 examples/context_regression.py
```

This builds a small monorepo, applies a change that passes the project's own tests but breaks three contract checks, then repairs it.
