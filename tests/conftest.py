"""Shared pytest configuration.

Tests must not touch the network by default. Tests that talk to a live archive are
marked ``@pytest.mark.remote`` and only run with ``pytest --remote``.
"""

from __future__ import annotations

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--remote",
        action="store_true",
        default=False,
        help="run tests marked @pytest.mark.remote against live archives",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--remote"):
        return
    skip_remote = pytest.mark.skip(reason="live archive test; pass --remote to run")
    for item in items:
        if "remote" in item.keywords:
            item.add_marker(skip_remote)


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests (via anyio's pytest plugin, shipped with anyio) on asyncio only."""
    return "asyncio"
