# Release checklist

1. Open each page in `loading.DOCS`. If a rule changed, update `loading.py`, `docs/AGENT_FILES.md` and its test. Then move `VERIFIED` and the date in the document.
2. Set the version in `constants.py`, `__init__.py`, `pyproject.toml` and `.claude-plugin/plugin.json`, and the action version in `README.md`.
3. Run `python3 scripts/sync-skill.py`, then `sh scripts/verify-release.sh`.
4. Run RepoMoor on a few public repositories and check every finding by hand.
5. Update `CHANGELOG.md` and `docs/ROADMAP.md`.
6. Merge, wait for CI on all platforms, then tag and publish the release.
