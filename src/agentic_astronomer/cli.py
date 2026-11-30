"""``agentic-astronomer`` command-line interface.

Exposes the same library functions as the MCP server, for humans and scripts.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from agentic_astronomer import __version__


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agentic-astronomer",
        description="Retrieve astronomical data from telescope archives.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_subparsers(dest="command", metavar="COMMAND")
    # Subcommands are added in later phases, mirroring the MCP tools.
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
