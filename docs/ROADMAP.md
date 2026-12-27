# Roadmap

Goal: a team can tell whether a change breaks what its coding agents are told, and later, whether the agents still work within
the team's rules. Unchecked items are not built. Order can change with feedback.

## 1. Correct regression engine (0.3)

- [x] What each agent reads, predicted from vendor documentation, with loading states instead of prose.
- [x] New, fixed, worsened and unverified problems, matched by structured identity.
- [x] A GitHub Action that compares a pull request with the exact version before it, in one run.

## 2. Instruction contracts (0.3)

- [x] `instruction_loaded`, `file_exists` and `max_startup_tokens` in a strictly validated JSON file.
- [x] The contracts from before a change are enforced on it.

## 3. Scope coverage (0.3)

- [x] One table of folders, agents and declared contracts (`repomoor coverage`).
- [x] Which agents, folders and contracts a changed instruction file touches.
- [x] Rule patterns (`paths`, `globs`, `applyTo`) that no longer match any file, only where the vendor documents the matching.

## 4. Runtime evidence (0.3)

- [x] Read a small, sanitised record of what an agent reports it loaded, and compare it with the prediction.
- [x] One adapter, for Claude Code's documented `InstructionsLoaded` hook.
- [ ] Try the adapter on logs from live sessions, and publish what differs from the documentation.

## 5. Behavioural verification

- [ ] Check externally recorded evidence against simple rules: files that must not change, changes that must come together, test results.

## 6. Isolated execution (optional, separate)

- [ ] A design for running agents in a sandbox, outside this package. The static tool will keep working without it.

## Smaller items

- [x] Published on PyPI, so `uvx repomoor` works.
- [ ] Windows: junction handling and a race-safe writer.
- [ ] SARIF output for GitHub code scanning.

## Rules for every release

- No loading rule without a link to the vendor's documentation.
- No savings or quality claim without published, repeatable measurements.
- New checks are tried on real public repositories first. A noisy check does not ship.
- Unknown is never reported as a pass, and a prediction is never called an observation.

The tool installers and benchmarks planned for the first version are parked. See the [adapter proposal](ADAPTER_SPEC.md).
