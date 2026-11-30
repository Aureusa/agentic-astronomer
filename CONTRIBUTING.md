# Contributing

Thanks for helping. Contributions of new archives, bug fixes and skills are all welcome.

## Setup

```bash
git clone https://github.com/Aureusa/agentic-astronomer.git
cd agentic-astronomer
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

## License

By contributing you agree that your contributions are licensed under the BSD-3-Clause
license of this project.
