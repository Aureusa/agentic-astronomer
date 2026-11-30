# agentic-astronomer

An open-source toolbox that lets Claude and other MCP-capable agents retrieve
astronomical data from telescope archives (Euclid, Gaia, MAST, HiPS cutouts, SIMBAD, …).

> **Status: pre-alpha.** The core library and the first archives work from Python; the
> MCP server tools come next. See [TODO.md](TODO.md) for the roadmap.

## Archives

| Name | Data | Cone search | Cutouts | ADQL | Login | Coverage |
|---|---|---|---|---|---|---|
| `euclid-dr1` | Euclid DR1 (2026), ESA | MER catalogue (Wide Survey) | VIS, NISP Y/J/H | yes | optional | ~2,400 deg² |
| `euclid-q1` | Euclid Q1 (2025), ESA | MER catalogue | VIS, NISP Y/J/H | yes | optional | Deep Fields, ~63 deg² |
| `gaia` | Gaia DR3 (ESA, AIP mirror) | gaia_source | – | yes | – | all sky |
| `vizier` | any VizieR catalogue (CDS, CfA mirror) | `table="I/355/gaiadr3"` | – | – | – | per catalogue |
| `simbad` | SIMBAD objects (CDS, Harvard mirror) | basic | – | yes | – | all sky |
| `hips2fits` | any HiPS survey (CDS) | – | `band="DSS2-red"`, `"PanSTARRS-g"`, any HiPS ID | – | – | per survey |
| `mast` | HST, JWST, TESS, … (STScI) | `search_products` / `download_product` | `"TESS[:sector]"`, `"HST:<filter>"` | – | optional token | pointed |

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
