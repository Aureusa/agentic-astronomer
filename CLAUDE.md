# CLAUDE.md

Instructions for agents (and people) developing this repository. The roadmap is in
[TODO.md](TODO.md).

## Layout

- `src/skyhound/core/`: coordinates, name resolution, cache, provenance, result types.
- `src/skyhound/archives/`: one module per archive, all implementing `archives/base.py`.
- `src/skyhound/mcp/server.py`: the MCP server. Thin.
- `src/skyhound/cli.py`: the CLI. Same functions as the MCP tools.
- `skills/`: agent workflows (`SKILL.md`); `.claude-plugin/` and `.mcp.json`: plugin packaging.

## Ground rules

- **Logic lives in the library, never in the MCP layer.** An MCP tool function is at most
  about 15 lines: validate arguments, call the library, format the result.
- **Never return pixels or big tables to the model.** Save data to disk and return a path
  plus a short summary (shape, WCS center, pixel scale, band, row count, a few stats).
- **Every result is reproducible.** Write `<file>.provenance.json` with: archive, service
  URL, archive environment/release, exact query or parameters, UTC timestamp,
  `skyhound` / `astroquery` / `astropy` versions, and the archive's required citation
  or acknowledgement text.
- **Cap everything.** Default row limit (500), default maximum cutout size, and say in the
  response when output was truncated.
- **Errors must be actionable.** For example "Archive X returned 503; try again or check
  `archive_status`", not a raw traceback.
- **No credentials in tool arguments, outputs or logs.** Archives get them from
  `CredentialStore` (env vars, keyring, credentials file, `~/.netrc`); people store them
  with `skyhound login <archive>`. Only `Credentials.summary()` may be shown.
- **Pin and verify library APIs.** The `mcp` SDK 2.x renamed `FastMCP` to
  `mcp.server.MCPServer`; check the installed version before writing server code. Do the
  same for astroquery modules, which change between releases.
- **Tests must not hit the network by default.** Sockets are blocked unless `--remote`
  is given. Record responses with `pytest-recording`
  (vcrpy). Mark live tests `@pytest.mark.remote`; they are skipped unless `--remote` is given.
- Work in small, PR-sized steps, and add each change to `CHANGELOG.md` under "Unreleased".

## MCP layer

- One tool per *action*, parameterized by `archive`; never one tool per archive.
- Each tool: parse the target with `parse_target`, call the library, return `.summary()`.
  Wrap it in `_tool_errors` so library errors reach the model as their message.
- The docstring is the tool description the model sees: what it does, when to use it,
  units. Keep `INSTRUCTIONS` (server-wide rules) short.
- Anything taking longer than ~30 s belongs in a background job (`core.jobs`), not a tool call.

## Commands

```bash
pip install -e ".[dev]"
pytest                 # offline suite (what CI runs)
pytest --remote        # include live-archive smoke tests
ruff check . && ruff format --check .
mypy                   # strict, on src/skyhound
```

Async tests use anyio's pytest plugin: mark them `@pytest.mark.anyio`.

## Releasing

Full checklist and the one-time PyPI setup: [CONTRIBUTING.md](CONTRIBUTING.md#releasing).

1. Set the version in **all four** places: `src/skyhound/__init__.py`,
   `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json` and `.mcp.json`
   (`skyhound==<version>`). `tests/test_packaging.py` fails if they differ.
2. `CHANGELOG.md`: move the entries under `## Unreleased` to `## <version> (<date>)` and
   leave an empty `## Unreleased` above it (the release notes are taken from that section).
3. Checks pass (`ruff`, `mypy`, `pytest`); `uv build` works.
4. Commit on `main`, tag `v<version>`; a person pushes `main` and then the tag. The release
   workflow publishes to PyPI and creates the GitHub release; never upload by hand.
5. Afterwards, check the PyPI page and `uvx --from skyhound==<version> skyhound --version`.

Patch releases (0.1.x) for fixes and docs; minor (0.x.0) for new tools, archives or skills.

## Adding an archive

**Choose the client first.** The `Archive` subclass is a thin adapter; the code that
talks to the service (the client) should come from, in order of preference:

1. **astroquery**, if it has a module for the archive (ESA Euclid/Gaia, MAST, ESO, IRSA,
   SIMBAD, VizieR, ...). Do not re-implement what astroquery already does.
2. **pyvo**, if the archive offers standard VO services (TAP, SIA, SSA): many surveys
   without an astroquery module still have these (e.g. check ASTRON's vo.astron.nl for
   LoTSS before writing anything LOFAR-specific).
3. **Our own client**, only when neither fits (e.g. the LOFAR Long Term Archive's
   staging and download services). Put it in `archives/clients/<name>.py` as plain
   HTTP code that knows nothing about `Archive`, results or provenance, follows
   astroquery's conventions (method names, astropy tables), and is tested on its own
   with recorded responses, so it could later be contributed upstream to astroquery.

If the archive is "a TAP service plus a catalogue table", subclass
`archives.tap.TapArchive` and set the class attributes (`endpoints`, `cone_table`,
`default_columns`, …); add a mirror as a second endpoint if one exists. Verify table
and column names against the live service's `TAP_SCHEMA`, not documentation alone.

Then:

1. Create `src/skyhound/archives/<name>.py` with a class implementing `Archive`
   (`name`, `capabilities`, `status()`, `citation()`, `coverage()`, and only the
   capabilities the archive supports: `cone_search()`, `cutout()`, `query()`,
   `search_products()` / `download_product()`). Data methods call
   `self._require_coverage(...)` first; downloads check the size before fetching.
   For `coverage()`, prefer the survey's published MOC (`MOCCoverage.from_mocserver(...)`
   for anything with a CDS HiPS or VizieR ID); use `AllSky`, `DecRange` or
   `PointedCoverage` where they fit. Build it once and return the same object.
   If the archive needs a login, set `auth_method` (`PASSWORD` or `TOKEN`),
   `auth_required`, `auth_host`, `auth_signup_url`, and write `_login(credentials)`: a
   few lines wrapping the archive's own mechanism (see "Login wrappers" below). Data
   methods call `self.ensure_login()` first.
2. Decorate the class with `@register` and add the module name to `BUILTIN_MODULES` in
   `archives/registry.py`, so `get_archive("<name>")` and `list_archives()` find it.
3. Add the archive's citation / acknowledgement text, returned by `citation()` and written
   into every provenance sidecar.
4. Add tests: recorded-response tests for each capability, and one `@pytest.mark.remote`
   smoke test.
5. Add a row to the archive table in `README.md` and an entry in `CHANGELOG.md`.

No MCP server changes should be needed: tools are generic and take an `archive` argument.
If you find yourself editing `mcp/server.py` to add an archive, the logic belongs in the
library instead.

## Login wrappers

Every archive logs in the same way from the outside (`archive.login()` /
`ensure_login()`, credentials from `CredentialStore`). Inside, `_login` adapts to the
archive. Typical shapes:

```python
# ESA TAP+ archives (Euclid, Gaia, ...): username + password
def _login(self, credentials: Credentials) -> None:
    self._tap.login(user=credentials.username, password=credentials.password)


# ESO: astroquery's public login() prompts or reads astroquery's keyring, so call the
# step that takes the password directly (check it still exists in the pinned version).
def _login(self, credentials: Credentials) -> None:
    self._eso._authenticate(username=credentials.username, password=credentials.password)


# MAST: API token instead of a password (auth_method = AuthMethod.TOKEN)
def _login(self, credentials: Credentials) -> None:
    self._observations.login(token=credentials.token)


# Services without astroquery support (e.g. LOFAR LTA): use a requests.Session with
# the service's own auth, or write the client's config file, here.
```

Raise (any exception) on a rejected login; `Archive.login` turns it into an actionable
`AuthenticationFailedError` without the password. Never log or return `credentials`.

