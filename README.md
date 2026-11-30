# agentic-astronomer

An open-source toolbox that lets Claude and other MCP-capable agents retrieve
astronomical data from telescope archives (Euclid, Gaia, MAST, HiPS cutouts, SIMBAD, …).

> **Status: pre-alpha.** The repository skeleton is in place; no archives are wired up yet.
> See [TODO.md](TODO.md) for the roadmap.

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

Install routes for end users (Claude Code plugin, `claude mcp add`, `pip`) will be
documented once the package is on PyPI.

## License

BSD-3-Clause. See [LICENSE](LICENSE).
