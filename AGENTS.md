# Repository instructions for coding agents

RepoMoor finds changes that break what AI coding agents are told in a repository. It is a
safety-first, project-local CLI. Read `docs/ARCHITECTURE.md`,
`docs/SAFETY.md`, and `docs/PRODUCT_SPEC.md` before altering its behavior.

- Keep apart what is predicted, what is observed and what is unknown. Unknown is never a pass, and no message text is used as an identifier.
- Never add a default operation that writes outside the explicitly selected project root.
- Never run external tool installers, `npx`, curl-to-shell, hooks, or package managers as part of analysis.
- Never overwrite an existing user file; guard parent symlinks and use exclusive creation.
- Treat repo manifests and agent configuration as untrusted inputs; never execute or print secrets from them.
- Keep current functionality standard-library-only; optional dependencies must be explicit.
- Every loading rule in `src/repomoor/loading.py` needs a vendor document in `DOCS`, a test, and matching text in `docs/AGENT_FILES.md`.
- Try new checks on real public repositories before shipping them. A false alarm is a bug.
- `src/` never runs git or any other program. The GitHub Action prepares the two folders that `repomoor compare` reads.
- After changing `src/repomoor/`, run `python3 scripts/sync-skill.py`.
- Add regression tests for every new config format, filesystem case, or adapter.
- Maintain the tool catalog and docs when recommendations change.
- `python3 -m unittest discover -s tests -v` is the test command.
- If `tests/test_golden.py` fails after an intended output change, regenerate with `REPOMOOR_UPDATE_GOLDEN=1 python3 -m unittest tests.test_golden` and review the `tests/golden/` diff; never regenerate to hide an unexplained change.
- Claims about savings must be labeled either measured independently, author-reported, or hypothetical.
