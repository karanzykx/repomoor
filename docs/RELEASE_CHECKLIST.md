# Release checklist

1. Open each page in `loading.DOCS`. If a rule changed, update `loading.py`, `docs/AGENT_FILES.md` and its test. Then move `VERIFIED` and the date in the document.
2. Set the version in `constants.py`, `__init__.py`, `pyproject.toml` and `.claude-plugin/plugin.json`, and the action version in `README.md`.
3. Run `python3 scripts/sync-skill.py`, then `sh scripts/verify-release.sh`.
4. Run RepoMoor on a few public repositories and check every finding by hand.
5. Update `CHANGELOG.md` and `docs/ROADMAP.md`.
6. Merge, wait for CI on all platforms, then tag and publish the release.
7. Publish to PyPI: Actions, "Publish to PyPI", "Run workflow", and enter the tag, for example `v0.3.2`. It tests and builds that tag and publishes it only if the version matches. A version on PyPI can never be replaced, only followed by a new one.

## Once, before the first publication

On <https://pypi.org/manage/account/publishing/>, add a pending publisher for GitHub with these values: project `repomoor`, owner `karanzykx`, repository `repomoor`, workflow `publish.yml`, environment `pypi`. No token is needed.

Links in `README.md` are absolute because PyPI shows that file as the project page.
