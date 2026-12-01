"""Phase 0 smoke tests: the package imports, the CLI runs, the MCP server starts."""

from __future__ import annotations

import os
import sys

import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

import agentic_astronomer
from agentic_astronomer import cli
from agentic_astronomer.mcp.server import create_server


def test_version() -> None:
    assert isinstance(agentic_astronomer.__version__, str)
    assert agentic_astronomer.__version__


def test_cli_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert agentic_astronomer.__version__ in capsys.readouterr().out


def test_cli_no_args_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 0
    assert "usage:" in capsys.readouterr().out


@pytest.mark.anyio
async def test_server_in_process_lists_tools() -> None:
    from test_mcp_tools import EXPECTED_TOOLS

    server = create_server()
    assert {t.name for t in await server.list_tools()} == EXPECTED_TOOLS


@pytest.mark.anyio
async def test_server_over_stdio_lists_tools() -> None:
    # Pass the full environment: the SDK's default is a minimal one, which drops
    # LD_LIBRARY_PATH and breaks interpreters from module systems (e.g. Lmod on HPC).
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "agentic_astronomer.mcp.server"],
        env=dict(os.environ),
    )
    async with (
        stdio_client(params) as (read, write),
        ClientSession(read, write) as session,
    ):
        init = await session.initialize()
        assert init.server_info.name == "agentic-astronomer"
        result = await session.list_tools()
        from test_mcp_tools import EXPECTED_TOOLS

        assert len(result.tools) == len(EXPECTED_TOOLS)
        assert init.instructions and "start_batch_cutouts" in init.instructions


@pytest.mark.remote
def test_remote_marker_is_skipped_by_default() -> None:
    """Placeholder showing the convention; replaced by real archive smoke tests."""
