# Roadmap

Unchecked items are planned, not shipped. Issues and feedback change the order.

## v0.2: What do agents actually read? (current)

- [x] Per-agent view for Claude Code, Codex, GitHub Copilot, Cursor and Gemini CLI, with a source for each rule.
- [x] Findings for hidden, duplicated, oversized, misnamed and out-of-date instructions.
- [x] Monorepo support with `--from`, and `--agents` to check only what a team uses.
- [x] CI support: `--strict`, `--github` and a GitHub Action.
- [x] A skill, so an agent can run the check and propose fixes.
- [x] `repomoor starter`: a short draft made only of commands the project defines.

## Next

- [ ] Publish to PyPI, so `uvx repomoor` works.
- [x] Pull request check that reports only what a change makes worse (`repomoor compare`).
- [ ] Compare the predicted files with what an agent reports it really loaded.
- [ ] More agents, each added only with a vendor document to cite.
- [ ] Check that `paths`, `globs` and `applyTo` patterns still match at least one file.
- [ ] Checks for skills: missing descriptions, broken links to bundled files.
- [ ] SARIF output for GitHub code scanning.
- [ ] Windows: junction handling and a race-safe writer.

## Parked

The first version planned to install and benchmark third-party tools. That is parked. It would need the gates in the
[adapter proposal](ADAPTER_SPEC.md) and the [benchmark method](BENCHMARKS.md), and nobody has asked for it.

## Rules for every release

- No loading rule without a link to the vendor's documentation.
- No savings claim without published, repeatable measurements.
- New checks are tried on real public repositories first. A noisy check does not ship.
