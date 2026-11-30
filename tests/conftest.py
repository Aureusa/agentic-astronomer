"""Shared pytest configuration.

Tests must not touch the network by default. Tests that talk to a live archive are
marked ``@pytest.mark.remote`` and only run with ``pytest --remote``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--remote",
        action="store_true",
        default=False,
        help="run tests marked @pytest.mark.remote against live archives",
    )


def pytest_configure(config: pytest.Config) -> None:
    # Offline by default: pytest-recording blocks sockets unless a cassette is replaying.
    if not config.getoption("--remote"):
        config.option.block_network = True


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--remote"):
        return
    skip_remote = pytest.mark.skip(reason="live archive test; pass --remote to run")
    for item in items:
        if "remote" in item.keywords:
            item.add_marker(skip_remote)


@pytest.fixture(autouse=True)
def isolated_cache(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Keep every test away from the user's real cache directory."""
    path = tmp_path_factory.mktemp("cache")
    monkeypatch.setenv("AGENTIC_ASTRONOMER_CACHE", str(path))
    return path


@pytest.fixture(autouse=True)
def isolated_credentials(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Never touch the real keyring, ~/.netrc or credentials file; clear credential env vars."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("AGENTIC_ASTRONOMER_CREDENTIALS", str(home / "credentials.netrc"))
    monkeypatch.setattr("agentic_astronomer.core.auth._usable_keyring", lambda: None)
    for name in list(os.environ):
        if name.startswith("AGENTIC_ASTRONOMER_") and name.endswith(
            ("_USERNAME", "_PASSWORD", "_TOKEN")
        ):
            monkeypatch.delenv(name)
    return home


@pytest.fixture
def anyio_backend() -> str:
    """Run async tests (via anyio's pytest plugin, shipped with anyio) on asyncio only."""
    return "asyncio"


def _strip_response_cookies(response: dict[str, Any]) -> dict[str, Any]:
    headers = response.get("headers", {})
    for name in [h for h in headers if h.lower() == "set-cookie"]:
        del headers[name]
    return response


@pytest.fixture(scope="module")
def vcr_config() -> dict[str, object]:
    """pytest-recording: never store credentials or session cookies (requests or responses);
    match POST bodies (TAP sends ADQL there)."""
    return {
        "before_record_response": _strip_response_cookies,
        "filter_headers": ["authorization", "cookie", "set-cookie"],
        "filter_post_data_parameters": ["username", "password"],
        "decode_compressed_response": True,
        "match_on": ["method", "scheme", "host", "port", "path", "query", "body"],
    }
