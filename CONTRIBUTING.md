# Contributing

Thanks for helping. Contributions of new archives, bug fixes and skills are all welcome.

## Setup

```bash
git clone https://github.com/Aureusa/skyhound.git
cd skyhound
pip install -e ".[dev]"
pytest
```

## Before opening a pull request

- `ruff check . && ruff format --check . && mypy && pytest` all pass.
- New behaviour has tests that run offline (recorded responses). Live-archive tests are
  marked `@pytest.mark.remote` and run only with `pytest --remote`.
- `CHANGELOG.md` has an entry under "Unreleased".
- Keep pull requests small and focused.

The design rules (logic in the library, thin MCP layer, provenance sidecars, row limits,
actionable errors) and the step-by-step checklist for adding an archive are in
[CLAUDE.md](CLAUDE.md). They apply to human contributors too.

## Releasing

One version number lives in `src/skyhound/__init__.py`, `.claude-plugin/plugin.json`,
`.claude-plugin/marketplace.json` and `.mcp.json` (which pins `skyhound==<version>` so the
plugin's skills and server always match); `tests/test_packaging.py` fails if they differ.

1. Set the new version in those four files.
2. In `CHANGELOG.md`, rename `## Unreleased` to `## <version> (<date>)` and start a new
   empty `## Unreleased` above it.
3. Check the build locally: `uv build`, then install the wheel into a fresh environment and
   run `python scripts/check_install.py --live`.
4. Merge to `main`, then tag and push: `git tag v<version> && git push origin v<version>`.
   The release workflow checks the tag against the version, builds, smoke-tests the wheel,
   publishes to PyPI (trusted publishing) and creates the GitHub release with the changelog
   section.

One-time PyPI setup: on pypi.org, add a *pending trusted publisher* for project `skyhound`,
owner `Aureusa`, repository `skyhound`, workflow `release.yml`, environment `pypi`, and
create the `pypi` environment in the GitHub repository settings.

## License

By contributing you agree that your contributions are licensed under the BSD-3-Clause
license of this project.
