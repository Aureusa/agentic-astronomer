"""Smoke-test an installed skyhound (run it with the Python of the environment to test).

    python scripts/check_install.py [--live]

1. ``skyhound --version`` runs and matches the package version.
2. ``skyhound-mcp`` starts over stdio, completes the MCP handshake and lists its tools.
3. With ``--live``: one real tool call over MCP (an HST PSF from the STScI library), which
   exercises the network, the output folder and the provenance sidecar.

Used by CI on the built wheel and for clean-install tests. Exit code 0 = all good.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EXPECTED_TOOLS = {"get_cutout", "cone_search", "get_psf", "start_batch_cutouts", "citations"}


def check_cli() -> str:
    import skyhound

    exe = shutil.which("skyhound")
    assert exe, "skyhound is not on PATH"
    out = subprocess.run([exe, "--version"], capture_output=True, text=True, check=True).stdout
    assert skyhound.__version__ in out, f"version mismatch: {out!r} vs {skyhound.__version__}"
    print(f"cli ok: {out.strip()} ({exe})")
    return skyhound.__version__


async def check_mcp(live: bool, out_dir: Path) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    exe = shutil.which("skyhound-mcp")
    assert exe, "skyhound-mcp is not on PATH"
    env = {**os.environ, "SKYHOUND_OUTPUT": str(out_dir)}
    params = StdioServerParameters(command=exe, args=[], env=env)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        assert init.server_info.name == "skyhound", init.server_info.name
        tools = {t.name for t in (await session.list_tools()).tools}
        missing = EXPECTED_TOOLS - tools
        assert not missing, f"missing tools: {missing}"
        print(
            f"mcp ok: server {init.server_info.name} {init.server_info.version}, {len(tools)} tools"
        )
        if live:
            result = await session.call_tool(
                "get_psf", {"archive": "mast", "target": "150.1 2.2", "band": "HST:F814W"}
            )
            assert not result.is_error, result.content
            summary = result.structured_content or json.loads(result.content[0].text)
            assert Path(summary["path"]).exists() and summary["kind"] == "library", summary
            print(f'live ok: HST F814W PSF, FWHM {summary["fwhm_arcsec"]}", {summary["path"]}')


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--live", action="store_true", help="also make one real tool call")
    args = parser.parse_args()
    check_cli()
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(check_mcp(args.live, Path(tmp)))
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
