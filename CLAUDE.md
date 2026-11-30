# CLAUDE.md

Instructions for agents (and people) developing this repository. The roadmap is in
[TODO.md](TODO.md).

## Layout

- `src/agentic_astronomer/core/`: coordinates, name resolution, cache, provenance, result types.
- `src/agentic_astronomer/archives/`: one module per archive, all implementing `archives/base.py`.
- `src/agentic_astronomer/mcp/server.py`: the MCP server. Thin.
- `src/agentic_astronomer/cli.py`: the CLI. Same functions as the MCP tools.
- `skills/`: agent workflows (`SKILL.md`); `.claude-plugin/` and `.mcp.json`: plugin packaging.

## Ground rules

- **Logic lives in the library, never in the MCP layer.** An MCP tool function is at most
  about 15 lines: validate arguments, call the library, format the result.
- **Never return pixels or big tables to the model.** Save data to disk and return a path
  plus a short summary (shape, WCS center, pixel scale, band, row count, a few stats).
- **Every result is reproducible.** Write `<file>.provenance.json` with: archive, service
  URL, archive environment/release, exact query or parameters, UTC timestamp,
  `agentic_astronomer` / `astroquery` / `astropy` versions, and the archive's required citation
  or acknowledgement text.
- **Cap everything.** Default row limit (500), default maximum cutout size, and say in the
  response when output was truncated.
- **Errors must be actionable.** For example "Archive X returned 503; try again or check
  `archive_status`", not a raw traceback.
- **No credentials in tool arguments.** Read them from environment variables or the
  astroquery keyring.
- **Pin and verify library APIs.** The `mcp` SDK 2.x renamed `FastMCP` to
  `mcp.server.MCPServer`; check the installed version before writing server code. Do the
  same for astroquery modules, which change between releases.
- **Tests must not hit the network by default.** Record responses with `pytest-recording`
  (vcrpy). Mark live tests `@pytest.mark.remote`; they are skipped unless `--remote` is given.
- Work in small, PR-sized steps, and add each change to `CHANGELOG.md` under "Unreleased".

## Commands

```bash
pip install -e ".[dev]"
pytest                 # offline suite (what CI runs)
pytest --remote        # include live-archive smoke tests
ruff check . && ruff format --check .
mypy                   # strict, on src/agentic_astronomer
```

Async tests use anyio's pytest plugin: mark them `@pytest.mark.anyio`.

## Adding an archive

1. Create `src/agentic_astronomer/archives/<name>.py` with a class implementing `Archive`
   (`name`, `capabilities`, `status()`, `citation()`, and only the capabilities the archive
   supports: `cone_search()`, `cutout()`, `query()`, …).
2. Register it so that `get_archive("<name>")` and `list_archives()` find it.
3. Add the archive's citation / acknowledgement text, returned by `citation()` and written
   into every provenance sidecar.
4. Add tests: recorded-response tests for each capability, and one `@pytest.mark.remote`
   smoke test.
5. Add a row to the archive table in `README.md` and an entry in `CHANGELOG.md`.

No MCP server changes should be needed: tools are generic and take an `archive` argument.
If you find yourself editing `mcp/server.py` to add an archive, the logic belongs in the
library instead.
