from __future__ import annotations

import io
import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from agentic_astronomer import cli
from agentic_astronomer.archives import register, registry
from agentic_astronomer.core.auth import CredentialStore
from test_auth import PasswordArchive, TokenArchive  # tests/ is on sys.path (rootdir import)


@pytest.fixture(autouse=True)
def fake_archives() -> Iterator[None]:
    classes, instances = dict(registry._classes), dict(registry._instances)
    register(PasswordArchive)
    register(TokenArchive)
    yield
    registry._classes.clear()
    registry._classes.update(classes)
    registry._instances.clear()
    registry._instances.update(instances)


@pytest.fixture
def store(tmp_path: Path) -> CredentialStore:
    return CredentialStore(file=tmp_path / "creds.netrc", home_netrc=None)


def run(
    args: list[str], store: CredentialStore, monkeypatch: pytest.MonkeyPatch, stdin: str = ""
) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    return cli.main(args, store=store)


def test_login_verifies_and_saves(
    store: CredentialStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(["login", "pw-archive", "-u", "bob", "--stdin"], store, monkeypatch, "right\n")
    assert code == 0
    out = capsys.readouterr().out
    assert "Logged in to 'pw-archive'" in out
    assert str(store.file) in out
    creds = store.get("pw-archive")
    assert creds is not None
    assert (creds.username, creds.password) == ("bob", "right")


def test_login_prompts_with_getpass(
    store: CredentialStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("builtins.input", lambda prompt: "bob")
    monkeypatch.setattr("getpass.getpass", lambda prompt: "right")
    assert cli.main(["login", "pw-archive"], store=store) == 0
    assert store.get("pw-archive") is not None


def test_wrong_password_is_not_saved(
    store: CredentialStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code = run(["login", "pw-archive", "-u", "bob", "--stdin"], store, monkeypatch, "wrong\n")
    assert code == 1
    assert "failed" in capsys.readouterr().err
    assert store.get("pw-archive") is None


def test_no_verify_saves_without_login(
    store: CredentialStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    args = ["login", "pw-archive", "-u", "bob", "--stdin", "--no-verify"]
    assert run(args, store, monkeypatch, "anything\n") == 0
    assert store.get("pw-archive") is not None


def test_token_login(store: CredentialStore, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(["login", "token-archive", "--stdin"], store, monkeypatch, "tok-123\n") == 0
    creds = store.get("token-archive")
    assert creds is not None
    assert creds.token == "tok-123"


def test_empty_secret_not_saved(store: CredentialStore, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(["login", "token-archive", "--stdin"], store, monkeypatch, "\n") == 1
    assert store.get("token-archive") is None


def test_unknown_archive(
    store: CredentialStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(["login", "nope"], store, monkeypatch) == 1
    assert "Unknown archive 'nope'" in capsys.readouterr().err


def test_logout(
    store: CredentialStore, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(["login", "pw-archive", "-u", "bob", "--stdin"], store, monkeypatch, "right\n")
    assert cli.main(["logout", "pw-archive"], store=store) == 0
    assert "Removed credentials" in capsys.readouterr().out
    assert store.get("pw-archive") is None


def test_auth_status_lists_only_login_archives(
    store: CredentialStore, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["auth-status"], store=store) == 0
    statuses = json.loads(capsys.readouterr().out)
    names = {s["archive"] for s in statuses}
    assert {"pw-archive", "token-archive"} <= names
    assert "gaia" not in names  # no login needed
    assert all(s["credentials_found"] is False for s in statuses)
