# agentic-astronomer

An open-source toolbox that lets Claude and other MCP-capable agents retrieve
astronomical data from telescope archives (Euclid, Gaia, MAST, HiPS cutouts, SIMBAD, …).

> **Status: pre-alpha.** The library, CLI, MCP server and first skills work; packaging
> comes next. See [TODO.md](TODO.md) for the roadmap.

## Does it help?

![Tasks done, cost and wall-clock time for 17 tasks: plain Claude Code vs Claude Code with agentic-astronomer](docs/figures/eval-v0.1-summary.png)

We gave Claude Code (Sonnet 5.5) 17 realistic astronomy data tasks twice: once as a plain
session with its usual tools (shell, files, web search), and once with the
agentic-astronomer MCP server and skills. Both had the same Python environment, including
astroquery. The tasks range from "make Euclid cutouts for every source in this file" and
"build a 300-galaxy training set split by sky region" to "is NGC 6505 in Euclid DR1?" and
a password pasted into the prompt. With agentic-astronomer, 16 of 17 tasks were done
(plain: 11), at about 60 % of the cost and 40 % of the wall-clock time.

"Done" is a pass/fail check. Every run was also scored 1-100 against a per-case rubric
(product 50, following the request 20, answer 20, efficiency 10). By hand, the runs score
**94 on average with agentic-astronomer and 55 plain**. An automatic grader (a blind model
reading measured facts about the files) agrees with the hand scores (r = 0.90, mean
difference 11 points) but is more lenient with partial work.

![Graded scores per task, by hand, plain vs agentic-astronomer, and the automatic grader against the hand scores](docs/figures/eval-v0.1-scores.png)

A task counts as done only if every *outcome* check passes. These checks look at what the
session produced (files, image positions, pixel scales, FITS headers, the answer), not at
which tools it used, so they apply equally to both setups.
[Per-task results](docs/figures/eval-v0.1-per-case.png) ·
[raw numbers](docs/figures/eval-v0.1-results.csv) ·
[the tasks and checks](evals/cases.md).

Caveats:

- **One run per task.** Agent runs vary; a few results could flip on a re-run. Repeated
  runs with error bars are planned.
- **Small, home-made task set** (17 tasks, written by the authors), weighted towards Euclid.
  It measures this tool on its intended jobs, not general astronomy ability.
- **One plain run was stopped by hand.** The plain machine-learning-set task (A5) was cancelled
  after 28 minutes without a single cutout and counted as not done. Its cost was estimated
  from its token use, since a cancelled session reports none.
- **Five checks were relaxed after the run** so that equally valid results in another form
  count. For example, a flag list in the answer instead of a file, or PNG images instead of
  FITS. This helped only the plain setup; [cases.md](evals/cases.md) lists them.
- **Both setups failed one task** (Z1: barred spirals from a published catalogue). Each found
  the catalogue and selected good galaxies, but made no cutouts.
- Cost is the API cost reported by Claude Code; time includes waiting for archives and
  background jobs.

## Archives

| Name | Data | Cone search | Cutouts | PSF | ADQL | Login | Coverage |
|---|---|---|---|---|---|---|---|
| `euclid-dr1` | Euclid DR1 (2026), ESA | MER catalogue (Wide Survey) | VIS, NISP Y/J/H | survey model (MER PSF grid; also DES g/r/i/z) | yes | optional | ~2,400 deg² |
| `euclid-q1` | Euclid Q1 (2025), ESA | MER catalogue | VIS, NISP Y/J/H | survey model | yes | optional | Deep Fields, ~63 deg² |
| `gaia` | Gaia DR3 (ESA, AIP mirror) | gaia_source | – | – | yes | – | all sky |
| `vizier` | any VizieR catalogue (CDS, CfA mirror) | `table="I/355/gaiadr3"` | – | – | – | – | per catalogue |
| `simbad` | SIMBAD objects (CDS, Harvard mirror) | basic | – | – | yes | – | all sky |
| `hips2fits` | any HiPS survey (CDS) | – | `band="DSS2-red"`, `"PanSTARRS-g"`, any HiPS ID | empirical (linear HiPS only) | – | – | per survey |
| `mast` | HST, JWST, TESS, … (STScI) | `search_products` / `download_product` | `"TESS[:sector]"`, `"HST:<filter>"` | library: `"HST:F814W"`, `"JWST:F200W"`, … | – | optional token | pointed |
| `panstarrs` | Pan-STARRS1 DR2 stacks (STScI) | – | g, r, i, z, y (calibrated) | empirical | – | – | Dec > −30° |
| `legacysurvey` | Legacy Surveys DR10 (NOIRLab) | – | g, r, i, z (calibrated) | empirical | – | – | ~20,000 deg² |

```python
from agentic_astronomer.archives import get_archive
from agentic_astronomer.core import parse_coordinates

dr1 = get_archive("euclid-dr1")
target = parse_coordinates("04:04:57.6 -48:25:12")
print(dr1.check_coverage(target).message)
print(dr1.cone_search(target, radius_arcsec=10).summary())
print(dr1.cutout(target, size_arcsec=20, band="VIS").summary())
```

## What's in the repo

| Layer | Where | What it does |
|---|---|---|
| Python library | `src/agentic_astronomer/` | All the logic. Usable without any AI. |
| CLI | `agentic-astronomer` | The same functions, for people and scripts. |
| MCP server | `agentic-astronomer-mcp` | A thin wrapper that exposes the library as tools. |
| Skills | `skills/*/SKILL.md` | Written workflows that tell the agent how to use the tools well. |
| Claude Code plugin | `.claude-plugin/`, `.mcp.json` | Bundles the server and skills for a one-step install. |

Tools never return pixels or large tables to the model. They write data to disk and return
a path, a short summary and a `<file>.provenance.json` sidecar with the query, versions and
the archive's citation text.

## Install (development)

```bash
git clone https://github.com/Aureusa/agentic-astronomer.git
cd agentic-astronomer
pip install -e ".[dev]"
pytest                      # offline tests
pytest --remote             # also run tests against live archives
agentic-astronomer --version
agentic-astronomer-mcp      # starts the MCP server on stdio
```

## Cutouts for a whole list of objects

Give a source list and get one cutout per object. The list can be a text file (one
`RA Dec`, sexagesimal position or object name per line), any table (CSV, ECSV, FITS,
VOTable, e.g. a `cone_search` result) or a URL; RA/Dec columns are detected.

```bash
agentic-astronomer batch-cutouts targets.csv --archive euclid-dr1 --band VIS --size 10
# run it in the background instead (on a cluster: through Slurm)
export AGENTIC_ASTRONOMER_SLURM_ARGS="-p cpu-short -t 02:00:00 -c 4 --mem 4G"
agentic-astronomer batch-cutouts targets.csv --archive euclid-dr1 --band VIS --size 10 --background slurm
agentic-astronomer job-status
# look at them
agentic-astronomer quicklook agentic-astronomer-data/batches/<batch>/ --sample 100
agentic-astronomer citations agentic-astronomer-data/batches/<batch>/
```

Batches are resumable (re-running keeps finished cutouts) and write a `manifest.csv`
with the status of every object (ok / exists / outside / failed). Objects outside the
archive's footprint are skipped without a request.

## PSFs

`get_psf` (one) and `start_psf_batch` (many positions × surveys) return the PSF as a FITS
image: odd size, sum 1, peak in the central pixel, on the survey's pixel grid, with its
kind and FWHM in the header and provenance:

- **survey model**: Euclid's own MER PSF grids (read as one stamp with HTTP range requests,
  ~8 MB instead of the 1.5 GB file);
- **library**: STScI's empirical HST (ACS, WFC3, WFPC2) and JWST (NIRCam per detector,
  NIRISS, MIRI) PSFs;
- **empirical**: built from isolated Gaia stars in a 10′ image of the field (photutils
  ePSF), for any archive with calibrated images. Display-scaled images (e.g. the CDS HiPS
  of Pan-STARRS, DSS plates) are detected and refused.

```bash
agentic-astronomer psf "61.24 -48.42" --archive euclid-dr1 --band VIS
agentic-astronomer psf-batch euclid-dr1:VIS euclid-dr1:NIR_H mast:JWST:F200W panstarrs:r --target "150.1 2.2"
```

## Validation notebooks

[`notebooks/`](notebooks/) has executed notebooks that check what the tools and agents
produced against independent references: [`cutouts.ipynb`](notebooks/cutouts.ipynb)
(positions, batches, training-set splits, blank cutouts, study selections) and
[`psfs.ipynb`](notebooks/psfs.ipynb) (Euclid model vs empirical PSFs, HST/JWST against
the diffraction limit, ground-based PSFs and agent PSF runs).

## MCP tools

`resolve_object`, `list_archives`, `archive_status`, `auth_status`, `check_coverage`,
`cone_search`, `get_cutout`, `run_query`, `search_products`, `download_product`,
`preview_table`, `quicklook`, `citations`, `start_batch_cutouts`, `start_target_cutouts`,
`job_status`, `cancel_job`, `inspect_data_record`, `download_data_file` (catalogues
published with papers on Zenodo), `get_psf`, `start_psf_batch`. Run the server with `agentic-astronomer-mcp` (stdio).

## Logging in to archives

Some archives need an account for non-public data (ESA, ESO) or an API token (MAST).
Log in once from a terminal; the agent never sees your password:

```bash
agentic-astronomer login euclid-esa        # prompts for username/e-mail and password
agentic-astronomer auth-status             # which archives need a login, what is stored
agentic-astronomer logout euclid-esa
```

Credentials go to the system keyring if there is one, otherwise to
`~/.config/agentic-astronomer/credentials.netrc` (readable only by you). You can also
set `AGENTIC_ASTRONOMER_<ARCHIVE>_USERNAME` / `_PASSWORD` / `_TOKEN`, or reuse an
existing `~/.netrc` entry for the archive's host.

Install routes for end users (Claude Code plugin, `claude mcp add`, `pip`) will be
documented once the package is on PyPI.

## License

BSD-3-Clause. See [LICENSE](LICENSE).
