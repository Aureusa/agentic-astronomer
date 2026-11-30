"""MCP server for agentic-astronomer (stdio transport).

Each tool is a thin wrapper: validate arguments, call the library, return a short
summary. Data is written to disk; tools return paths, never pixels or large tables.

Written against the ``mcp`` Python SDK 2.x, where the high-level server class is
``mcp.server.MCPServer`` (it was ``FastMCP`` in 1.x).
"""

from __future__ import annotations

from mcp.server import MCPServer

from agentic_astronomer import __version__

INSTRUCTIONS = (
    "Tools for retrieving astronomical data from telescope archives. "
    "Results are saved to disk; tools return a file path plus a short summary."
)


def create_server() -> MCPServer:
    """Build the MCP server with all tools registered."""
    server: MCPServer = MCPServer(
        name="agentic-astronomer",
        instructions=INSTRUCTIONS,
        version=__version__,
    )
    # Tools are registered here in Phase 3.
    return server


def main() -> None:
    """Entry point for the ``agentic-astronomer-mcp`` console script."""
    create_server().run(transport="stdio")


if __name__ == "__main__":
    main()
