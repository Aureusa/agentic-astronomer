# skyhound — TODO

An open-source toolbox that lets Claude (and other MCP-capable agents) retrieve
astronomical data from telescope archives. It is shipped as **one repo, four layers**:

1. **Python library** (`skyhound`): all real logic. Usable without any AI.
2. **MCP server** (`skyhound-mcp`): a thin wrapper exposing the library as tools.
3. **Skills** (`skills/*/SKILL.md`): written workflows that tell the agent *how* to use the tools well.
4. **Claude Code plugin** (`.claude-plugin/`): bundles the MCP server and skills so users install everything in one step.

> Name `skyhound` is a placeholder. Check that the name is free on PyPI and GitHub
> before Phase 0 ends, and rename everywhere if needed.

---

## Ground rules for the agent working on this

- **Logic lives in the library, never in the MCP layer.** MCP tool functions should be
  ≤ ~15 lines: validate args, call the library, format the result.
- **Never return pixels or big tables to the model.** Tools save data to disk and return
  a path plus a short summary (shape, WCS center, pixel scale, band, row count, a few stats).
- **Every result is reproducible.** Write a provenance sidecar (`<file>.provenance.json`)
  with: archive, service URL, archive environment/release, exact query or parameters,
  UTC timestamp, `skyhound` / `astroquery` / `astropy` versions, and the citation /
  acknowledgement text required by that archive.
- **Cap everything.** Default row limit (e.g. 500), default max cutout size, and say
  explicitly in the response when output was truncated.
- **Errors must be actionable.** "Archive X returned 503; try again or check `archive_status`",
  not a raw traceback.
- **No credentials in tool arguments.** Read them from env vars or the astroquery keyring.
- **Pin and verify library APIs.** The `mcp` Python SDK 2.x renamed `FastMCP` → `MCPServer`;
  check the installed version's docs before writing server code. Same for astroquery modules.
- **Tests must not hit the network by default.** Record responses (`pytest-recording` / vcrpy)
  and mark live tests with `@pytest.mark.remote`, skipped unless `--remote` is passed.
- Small PR-sized steps. Update `CHANGELOG.md` under "Unreleased" with each change.

---

## Phase 0 — Repo skeleton

- [x] Create layout:
  ```
  skyhound/
  ├── .claude-plugin/
  │   ├── plugin.json            # plugin manifest (name, version, description, author)
  │   └── marketplace.json       # lets users add this repo as a plugin marketplace
  ├── .mcp.json                  # MCP server config used by the plugin
  ├── skills/
  │   └── <skill-name>/SKILL.md
  ├── src/skyhound/
  │   ├── __init__.py
  │   ├── core/                  # coords, name resolution, cache, provenance, result types
  │   ├── archives/              # one module per archive + base.py interface
  │   ├── mcp/server.py          # MCP server (thin)
  │   └── cli.py                 # `skyhound` CLI (same functions, for humans/scripts)
  ├── tests/
  ├── docs/
  ├── examples/
  ├── pyproject.toml
  ├── CLAUDE.md                  # instructions for agents developing THIS repo
  ├── README.md
  ├── CONTRIBUTING.md
  ├── CHANGELOG.md
  └── LICENSE                    # BSD-3-Clause (matches astropy/astroquery ecosystem)
  ```
- [x] `pyproject.toml` with hatchling or setuptools, Python ≥ 3.11, deps: `astropy`,
      `astroquery`, `mcp`, `numpy`, `pyvo`. Dev extras: `pytest`, `pytest-recording`, `ruff`, `mypy`.
- [x] Console scripts: `skyhound` (CLI) and `skyhound-mcp` (MCP server, stdio).
- [x] GitHub Actions: ruff, mypy, pytest (offline) on 3.11–3.13.
- [x] `CLAUDE.md` for contributors' agents: the ground rules above, how to run tests,
      "add an archive" checklist (Phase 3).
- [x] Acceptance: `pip install -e .[dev] && pytest` passes; `skyhound-mcp` starts and
      lists zero tools without crashing.

## Phase 1 — Core library

- [x] `core/results.py`: dataclasses `TableResult` (path, n_rows, columns, truncated) and
      `ImageResult` (path, shape, band, wcs_center, pixel_scale_arcsec, stats), each with
      `.summary()` → short dict for the model.
- [x] `core/coords.py`: parse "RA Dec" in deg or sexagesimal, galactic, or object name → `SkyCoord`.
- [x] `core/resolve.py`: name resolution via SIMBAD with NED fallback.
- [x] `core/cache.py`: on-disk cache keyed by hash(archive, params); configurable dir
      (`SKYHOUND_CACHE`, default `~/.cache/skyhound`).
- [x] `core/provenance.py`: write/read sidecar JSON as described in ground rules.
- [x] `archives/base.py`: abstract `Archive` interface:
      `name`, `capabilities` (cone_search / cutout / adql / spectra / products),
      `status()`, `cone_search()`, `cutout()`, `query()`, `citation()`.
- [x] Registry: `get_archive(name)`, `list_archives()`.
- [x] `core/auth.py` + `Archive.login()/ensure_login()/auth_status()`: one login interface for
      all archives (username/e-mail + password, or API token). Each archive wraps its own
      mechanism in a small `_login()`; credentials come from env vars, keyring, a 0600
      credentials file or `~/.netrc`. CLI: `skyhound login|logout|auth-status`.
- [x] `core/coverage.py`: every archive declares its sky footprint (`AllSky`, `DecRange`,
      `MOCCoverage` from the CDS MOCServer, `PointedCoverage`); `check_coverage` says whether
      a position/cone is inside, partial, outside or unknown; `check_coverage_all` ranks archives.
- [x] Unit tests for all of the above (no network).

## Phase 2 — First archives (MVP)

Each archive implements only the capabilities it supports, and declares its `coverage()`
(e.g. Euclid Q1 via `MOCCoverage.from_mocserver("CDS/P/Euclid/Q1/VIS", ...)`, Gaia `AllSky`,
MAST `PointedCoverage`).

- [x] **Euclid (ESA)**: `euclid-dr1` (DR1-Foundation, released 2026-11-12; default) and
      `euclid-q1`. Status (VOSI), cone search on the MER catalogue (DR1:
      `dr1.mer_catalogue_wide_survey`; deep-field tables via ADQL), ADQL, VIS/NISP cutouts
      from MER mosaics (astroquery cutout service). Catalogue queries use pyvo because
      astroquery's `Euclid.launch_job` swallows errors. Coverage: Q1 from the CDS MOCServer,
      DR1 built from the MER tile outlines (no DR1 MOC published yet).
- [ ] **Euclid (IRSA)** as alternative backend if ESA is down (SIA/TAP via pyvo or astroquery.ipac.irsa).
      Blocked 2026-11-30: IRSA's TAP and SIA returned 502 all day, so table names could not be
      verified. Do this when IRSA is back.
- [x] **Gaia DR3**: cone search, ADQL via the generic pyvo `TapArchive`, with the AIP mirror
      (gaia.aip.de) as fallback; the ESA Gaia Archive is down for the DR4 deployment
      (2026-11-30). Revisit when DR4 is out (new `gaiadr4` tables, citation).
- [x] **MAST** via `astroquery.mast`: `search_products` (observations, with filters),
      `download_product` (obsid -> recommended science files, or `obsid/filename`; total size
      checked against `max_mb` first), cutouts `band="TESS[:sector]"` (TESScut) and
      `band="HST:<filter>"` (HAPcut). Optional API-token login. Zcut not done (few fields).
- [x] **Generic cutouts** via CDS `hips2fits`: any HiPS survey (short names for DSS2, 2MASS,
      Pan-STARRS, AllWISE, GALEX, Euclid Q1), sampled at the survey's native scale, coverage
      checked per survey. Calls the service directly (astroquery.hips2fits needs Pillow and
      matplotlib even for FITS).
- [x] **SIMBAD / VizieR**: `vizier` (cone search in any catalogue via `table=`, CDS then CfA
      mirror, coverage per catalogue) and `simbad` (objects around a position, ADQL; CDS then
      Harvard mirror). Object info by name is `core.resolve` (MCP `resolve_object`).
      SIMBAD's default columns are not yet verified live: SIMBAD was down on 2026-11-30;
      run `pytest --remote -k simbad` when it is back.
- [ ] Recorded-response tests per archive + one `@remote` smoke test each.
      Recorded: Gaia, Euclid DR1 (cone + cutout), VizieR, hips2fits. Fakes for MAST and SIMBAD
      (MAST responses are too large to record usefully). Remote smoke tests for all.

## Phase 3 — Bulk work, quick-look and the MCP server

MCP tools are for interactive exploration (a few calls, seconds each). Bulk work (hundreds
to thousands of objects) runs as a background job through the library/CLI, not as
thousands of tool calls. Keep the tool surface small and generic (parameterized by
`archive`), not one tool per archive.

### 3a. Library and CLI

- [x] `core/sources.py`: read a source list from a plain `.txt` (RA Dec per line, degrees or
      sexagesimal, or object names), any table file (CSV, ECSV, FITS, VOTable, e.g. a
      `TableResult` we wrote), or a URL. Auto-detect RA/Dec columns (`ra`/`dec`,
      `RA_ICRS`/`DE_ICRS`, `right_ascension`/`declination`, `RAJ2000`/`DEJ2000`, `s_ra`/`s_dec`, …),
      an ID column, and a name column to resolve when there are no coordinates. Report what was
      detected; allow explicit column names.
- [x] `core/batch.py`: cutouts for every source in a list, for one archive and band. Resumable
      (skips files that exist), a manifest CSV (id, ra, dec, path, status, error), per-file
      provenance, a few parallel workers with polite rate limits, failures recorded not fatal,
      a hard cap on the number of objects.
- [x] `core/jobs.py`: run long work in the background and track it through a status file.
      Launchers: `local` (subprocess) and `slurm` (`sbatch`, arguments from
      `SKYHOUND_SLURM_ARGS`), chosen with `SKYHOUND_LAUNCHER`, so it also
      works on HPC clusters where login nodes must not run long jobs.
- [x] `core/quicklook.py`: FITS → PNG with asinh / linear / log / zscale-like stretches, and a
      labelled mosaic of many cutouts (grid, sorted or random sample). Pillow only, no matplotlib.
- [x] `core/citations.py`: collect the citation texts from provenance sidecars of a set of files.
- [x] `core/preview.py`: first rows / column stats of a saved table (for clients that cannot read
      files themselves).
- [x] CLI: `batch-cutouts`, `job-status`, `quicklook`, `citations`.

### 3b. MCP server

- [x] Server `instructions`: results are files not data; check coverage when unsure; never ask
      for passwords (send people to `skyhound login`); cite using the provenance files;
      for more than ~20 objects, use the batch job, not repeated `get_cutout` calls.
- [x] `resolve_object(name)` → coords + basic SIMBAD info
- [x] `list_archives()` → names, capabilities, bands, coverage, login
- [x] `archive_status(archive)`
- [x] `auth_status(archive?)` → which archives need a login and whether credentials are stored
      (never the secrets); on `AuthenticationRequiredError` the tool tells the user to run
      `skyhound login <archive>` in a terminal. No tool ever takes a password.
- [x] `check_coverage(target, radius_arcsec=0, archive?)` → coverage per archive (all archives if
      none given); data tools already refuse positions outside the footprint.
- [x] `cone_search(archive, target, radius_arcsec, columns?, table?, max_rows=500)` → `TableResult` summary
- [x] `get_cutout(archive, target, size_arcsec, band, out_dir?)` → `ImageResult` summary
- [x] `run_query(archive, adql, max_rows=500)` → `TableResult` summary
- [x] `search_products(archive, target, radius_arcsec, filters?)` / `download_product(archive,
      product_id, max_mb)`; stricter default limits through MCP (e.g. `max_mb=100`), since
      tool calls block and clients time out.
- [x] `preview_table(path, n_rows)` → first rows and column summary of a saved table.
- [x] `quicklook(paths, stretch?)` → returns a PNG the model can see (single cutout or mosaic).
- [x] `citations(paths)` → acknowledgement / citation text for the files used.
- [x] `start_batch_cutouts(source_list, archive, band, size_arcsec, …)` / `job_status(job_id)`.
- [x] Tool descriptions: one sentence on what, one on when to use it, units stated explicitly.
- [x] Tests: call every tool in-process with fake archives; stdio integration test lists tools.
- [ ] Try realistic tasks with an agent and write down where it struggles (input for Phase 4):
      "Euclid and HST cutouts of this lens candidate", "is my target in DR1?",
      "1000 VIS cutouts from this catalogue file", "inspect 50 of them".
      Verified so far by hand on 2026-11-30: DR1 cone search -> its table as source list ->
      40 VIS cutouts through a Slurm job (12.5 s) -> mosaic -> citations.
      First headless agent test (2026-11-30, Claude Code `-p` with only this MCP server):
      "Download M81 from Euclid DR1 and display it" -> the agent checked coverage first,
      found M81 (RA 148.89, Dec +69.07) is outside the DR1 and Q1 footprints, did not query,
      and offered alternatives. 3 turns, 18 s.
- [x] Re-test "download M81 from Euclid DR1 and display it". The first answer ("outside")
      was our bug: the DR1 footprint was built from MER tiles only, and the MER tile on M81
      (102160785) is missing from DR1. Fixed: the footprint now includes the observation
      stacks, and cutouts fall back to a stack when no MER tile contains the position (tiles
      are now checked against their outlines, not just the nearest centre). Re-test: the
      agent got a 600" VIS cutout of M81 from stack 4280.
- [x] `quicklook` crashed the MCP server on an 8170x8170 cutout (memory on the login node).
      Fixed: memory-mapped reading, block-averaging to <= 2048 px, stats from a subsample.

### 3c. Multi-archive cutouts of one target (requested)

- [x] "Download M81 from all archives that have it (at most 10 images) and show them":
      a job kind `target-cutouts` that, for one target, checks coverage in every archive with
      cutouts, picks up to `max_images` (default 10) archive/band combinations that cover it
      (e.g. Euclid VIS when covered, HST via MAST, DSS2, 2MASS, Pan-STARRS, WISE, GALEX via
      hips2fits), makes a cutout of each, then a labelled mosaic and a citations file. It runs
      as a background job (local or Slurm) started by the agent, not as many tool calls.
      Expose it as CLI `target-cutouts` and MCP `start_target_cutouts`; the
      `multiwavelength-lookup` skill uses it.
      Agent test (2026-11-30): it chose 1200" itself, started the job through Slurm; 10 images
      in 89 s (Euclid DR1 VIS, HST F814W, Pan-STARRS r/g, DSS2 red/blue, 2MASS K/J, WISE W1,
      GALEX NUV) with mosaic and citations.
- [x] `discover=True`: hundreds of HiPS surveys cover a famous object (475 for M81), so after
      Euclid and HST, pick surveys round-robin over wavelength regimes, finest first, one per
      family; `max_images` still caps the number fetched.
- [x] Background jobs refuse node-local `out_dir` (`/tmp`, `$TMPDIR`) with the Slurm launcher:
      the test agent put results in its `/tmp` scratchpad and the Slurm job wrote them on the
      compute node. The server instructions now say to leave `out_dir` unset.
- [x] `target-cutouts` skips Euclid observation stacks unless `allow_stacks=True` (their
      per-quadrant sky levels look like a patchwork around M81); when used, the mosaic label
      says "(obs. stack, no MER)". A direct `get_cutout` still falls back, with a note.
- [x] Euclid cutouts retry once: the ESA cutout service intermittently returns HTTP 500
      "CTYPE1 not found" on NISP stacks.
- [ ] Default cutout size from the object's size (e.g. 1.2 x SIMBAD `galdim_majaxis`) when the
      user gives none; currently 300" for `target-cutouts`, and the agent picks for
      `get_cutout`. Needs SIMBAD (down on 2026-11-30) to verify.
- [ ] Colour HiPS (e.g. `CDS/P/PanSTARRS/DR1/color-z-zg-g`) for quick-look PNGs: hips2fits can
      return PNG/JPEG for colour surveys; the agent suggested a Pan-STARRS colour view of M81.

## Phase 4 — Skills

Skills carry procedure and judgment; scripts in them call the library. Write them after
Phase 3, to fix failures actually seen in agent transcripts, not guessed ones.

- [ ] `skills/cutout-dataset/` (was `euclid-cutouts`) — bulk cutouts from a source list (file,
      URL, or a table we retrieved): use the batch job, never one tool call per object; band and
      size choices; normalization notes; train/test split by sky region; provenance and citations.
- [ ] `skills/inspect-cutouts/` — visual inspection with the quick-look tool: sample, mosaic,
      stretch choices, flag empty / saturated / edge / artefact cutouts. Study-specific
      reference files (e.g. strong lenses, mergers, low-surface-brightness) with what to look for.
      Started: `reference/artefacts.md` (Euclid observation-stack patchwork, Pan-STARRS
      over-subtraction near large galaxies, HST footprint edges, TESS pixels).
- [ ] `skills/multiwavelength-lookup/` — given a target: resolve, check which archives
      cover it, fetch a quick cutout per survey, summarize coverage.
- [ ] `skills/archive-etiquette/` — slimmed down once the server instructions carry the basics:
      async/batch jobs for large queries, per-archive acknowledgements.
- [ ] Each `SKILL.md`: frontmatter `name` + `description` (say *when* to use it), steps,
      pitfalls; keep under ~150 lines and move detail into reference files (DR1 table map,
      VizieR catalogue IDs, MAST filters).
- [ ] A small eval set: task prompts with expected outcomes, re-run when a skill or tool
      description changes.

## Phase 4b — PSF models (requested; top priority)

PSFs are needed to make mock images (convolve simulations, mock2real pipelines). One
call: `psf(target, band)` → a normalised PSF image (FITS, sum = 1) at that position, with
pixel scale, FWHM, source of the model and a provenance sidecar. Cover as many surveys
as possible; say clearly whether a PSF is the survey's own model or estimated from stars.

- [x] Library: `core/psf.py` (PSFResult: save, normalise, FWHM, summary), Archive capability
      `psf`, MCP tool `get_psf`, CLI `psf`.
- [x] Euclid DR1 / Q1: the MER PSF grid of the mosaic our cutouts come from (`GRID_PSF` in
      `<schema>.aux_mosaic`, all MER bands incl. DES g/r/i/z), one stamp via HTTP range requests.
- [x] Any image: empirical PSF from isolated, unsaturated Gaia stars in a cutout
      (photutils ePSF) — the fallback for Pan-STARRS, DSS, 2MASS, WISE, any HiPS survey.
- [x] HST: STScI empirical PSF libraries (STDPSF grids per filter and detector).
- [x] JWST: STScI empirical PSF library (NIRCam per detector, NIRISS, MIRI). STPSF (model PSFs
      at any position/time) remains a possible optional extra.
- [x] Several PSFs at once: list of positions / bands / surveys → one cube + table.
- [x] Skill (`psf-models`) + eval cases P1-P2; offline tests (synthetic data). Making mock
      images is out of scope (retrieval only).
- [x] Calibrated ground-based images for empirical PSFs: `panstarrs`, `legacysurvey`.
- [ ] Reader for PSFEx `.psf` files (e.g. the VIS team's per-quadrant models, Euclid
      observation-stack PSFs `DpdVisStackedFramePSF`), for positions without a MER tile.
- [ ] More survey models: SDSS psField, HSC PSF picker, Legacy Surveys per-brick PSFs, 2MASS/
      WISE (unWISE) PSF models; time- and position-dependent HST/JWST PSFs (STPSF).

## Phase 4c — Validation notebooks (requested)

Self-contained Jupyter notebooks that show and check what the tools and agents produce,
executed with outputs saved, under `notebooks/`.

- [x] `cutouts.ipynb`: single cutouts, multi-archive target cutouts, batches from a file,
      catalogue selections, blank cutouts (registry, `--blank` QC), study QC.
- [x] `psfs.ipynb`: PSFs per survey and band, profiles / FWHM, variation across a field,
      matched PSFs at one position, agent PSF runs.
- [ ] `evals.ipynb`: the v0.1 comparison (plain vs skyhound).

## Phase 4d — Graded evals (2026-12-01)

- [x] Rubrics per case (product 50 / request 20 / answer 20 / efficiency 10), blind grader on
      fact sheets from the run folders, hand-scoring notebook. First pass: 87.3 (mcp+skills)
      vs 61.3 (plain) over 19 cases.
- [ ] Calibrate: score 6-8 runs by hand (`score_by_hand.ipynb`), compare with the grader,
      adjust rubrics or grader instructions if they disagree.
- [ ] Grader variance: grade a few runs 3x (one plain P2 run scored 64 and 70 on two passes).
- [ ] Fix what the grades found: A5 cutouts are 65-66 px for "64x64 px" (the size in arcsec
      rounds; offer an exact pixel size), Z1 stops before the cutouts, C4 lists archives
      without checking them.

## Phase 5 — Claude Code plugin + distribution

- [x] `.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json` (checked against the
      current docs; `claude plugin validate .` passes). Skills load as `skyhound:<skill>`.
- [x] `.mcp.json` launching the server via `uvx --from skyhound==<version> skyhound-mcp`
      (pinned so the plugin's skills and server always match).
- [x] One version (0.1.0) in package, plugin, marketplace and `.mcp.json`; enforced by
      `tests/test_packaging.py`. `py.typed`. Explicit sdist file list (no local files).
- [x] Release workflow: tag `v<version>` -> build -> smoke-test the wheel -> PyPI (trusted
      publishing) -> GitHub release with the changelog section. CI builds and smoke-tests
      the wheel on every push (`scripts/check_install.py`).
- [x] README install section: plugin, `claude mcp add`, pip; Claude Desktop / Cursor /
      other MCP clients; HPC settings. Absolute image URLs (PyPI).
- [x] Clean install tested (2026-12-01, ALICE compute node): wheel into a fresh venv,
      CLI + MCP handshake + live tool call; `uvx --from <wheel>` route (61 packages, ~50 s
      on first start).
- [ ] One-time setup (repository owner): PyPI pending trusted publisher (project
      `skyhound`, workflow `release.yml`, environment `pypi`) and the `pypi` environment
      in the GitHub settings. Then release 0.1.0 (CONTRIBUTING.md, "Releasing").
- [ ] Until 0.1.0 is on PyPI the plugin's MCP server cannot start (it pins
      `skyhound==0.1.0`): release before announcing the plugin.
- [x] Plugin listing icon: `.claude-plugin/icon.png` (1024 px); logo in `docs/logo/` (SVG, PNGs 16-1024 px, favicon).
- [ ] Try the plugin end to end in a fresh Claude Code (marketplace add, install, a task).

## Phase 6 — Later

- [ ] More archives: Legacy Surveys / DESI, SDSS, Pan-STARRS, ESO, NED, IRSA (WISE, Spitzer), LSST/Rubin when public.
- [ ] LOFAR (LTA / LoTSS): not in astroquery; needs its own client and `_login` wrapper.
- [ ] Field inventory: "what is in this cutout" — region search over VizieR (top catalogues
      by hits), Euclid MER, Gaia, SIMBAD; catalogue overlay on the quick-look.
- [ ] Spectra retrieval (Euclid DR1 `spectra_source_*` / `combined_spectra`, SDSS/BOSS,
      DESI via SPARCL, Gaia XP, LAMOST) with the same path+summary pattern; "spectra of every
      galaxy in this cutout".
- [ ] Lightcurves (future extension): TESS / Kepler / K2 (MAST), ZTF (IRSA), Gaia DR3 epoch
      photometry, ASAS-SN; `get_lightcurve(target)` → one table per survey + a plot.
- [ ] Async ADQL jobs for large queries (TAP async), reusing the Phase 3 job machinery.
- [ ] Docs site (mkdocs-material) with per-archive pages.

## Definition of done for v0.1

- Euclid, Gaia, MAST, hips2fits and SIMBAD work through library, CLI and MCP.
- Offline test suite green in CI; remote smoke tests pass manually.
- Installable as a Claude Code plugin from the GitHub repo and as `uvx --from skyhound skyhound-mcp`.
- Every downloaded file has a provenance sidecar with citation text.
