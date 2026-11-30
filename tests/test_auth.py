from __future__ import annotations

import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from agentic_astronomer.archives import Archive, ArchiveStatus, registry
from agentic_astronomer.core import auth
from agentic_astronomer.core.auth import (
    AuthMethod,
    Credentials,
    CredentialStore,
    env_var_names,
)
from agentic_astronomer.core.coverage import AllSky, Coverage
from agentic_astronomer.core.errors import (
    AuthenticationFailedError,
    AuthenticationRequiredError,
    CredentialStoreError,
)


class FakeKeyring:
    """In-memory stand-in for the keyring module."""

    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, value: str) -> None:
        self.data[(service, key)] = value

    def delete_password(self, service: str, key: str) -> None:
        del self.data[(service, key)]


def file_store(tmp_path: Path, **kwargs: Any) -> CredentialStore:
    return CredentialStore(file=tmp_path / "creds.netrc", home_netrc=None, **kwargs)


# --- Credentials -------------------------------------------------------------------


def test_secrets_hidden_from_repr_and_summary() -> None:
    creds = Credentials("bob", "hunter2", "tok123")
    assert "hunter2" not in repr(creds)
    assert "tok123" not in repr(creds)
    summary = creds.summary()
    assert "hunter2" not in str(summary)
    assert summary == {
        "username": "bob",
        "has_password": True,
        "has_token": True,
        "source": "given",
    }


def test_satisfies() -> None:
    assert Credentials("bob", "pw").satisfies(AuthMethod.PASSWORD)
    assert not Credentials("bob").satisfies(AuthMethod.PASSWORD)
    assert not Credentials("bob", "pw").satisfies(AuthMethod.TOKEN)
    assert Credentials(token="t").satisfies(AuthMethod.TOKEN)


def test_env_var_names() -> None:
    assert env_var_names("euclid-esa") == {
        "username": "AGENTIC_ASTRONOMER_EUCLID_ESA_USERNAME",
        "password": "AGENTIC_ASTRONOMER_EUCLID_ESA_PASSWORD",
        "token": "AGENTIC_ASTRONOMER_EUCLID_ESA_TOKEN",
    }


# --- CredentialStore ---------------------------------------------------------------


def test_nothing_stored(tmp_path: Path) -> None:
    assert file_store(tmp_path).get("gaia") is None


def test_env_lookup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AGENTIC_ASTRONOMER_EUCLID_ESA_USERNAME", "bob@example.org")
    monkeypatch.setenv("AGENTIC_ASTRONOMER_EUCLID_ESA_PASSWORD", "pw")
    creds = file_store(tmp_path).get("euclid-esa")
    assert creds is not None
    assert (creds.username, creds.password, creds.source) == ("bob@example.org", "pw", "env")


def test_file_round_trip_with_awkward_password(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    password = 'p@ss word "quoted" \\ #hash'
    where = store.save("euclid-esa", Credentials("bob@example.org", password))
    assert where == str(store.file)
    assert stat.S_IMODE(store.file.stat().st_mode) == 0o600
    creds = store.get("euclid-esa")
    assert creds is not None
    assert (creds.username, creds.password, creds.source) == ("bob@example.org", password, "file")


def test_file_keeps_other_archives_and_tokens(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    store.save("euclid-esa", Credentials("bob", "pw1"))
    store.save("mast", Credentials(token="tok"))
    store.save("eso", Credentials("alice", "pw2"))
    mast = store.get("mast")
    assert mast is not None
    assert mast.token == "tok"
    assert mast.username is None
    euclid = store.get("euclid-esa")
    assert euclid is not None
    assert euclid.password == "pw1"


def test_env_takes_precedence_over_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = file_store(tmp_path)
    store.save("gaia", Credentials("from-file", "pw"))
    monkeypatch.setenv("AGENTIC_ASTRONOMER_GAIA_USERNAME", "from-env")
    monkeypatch.setenv("AGENTIC_ASTRONOMER_GAIA_PASSWORD", "pw")
    creds = store.get("gaia")
    assert creds is not None
    assert creds.username == "from-env"


def test_home_netrc_by_host(tmp_path: Path) -> None:
    netrc_file = tmp_path / ".netrc"
    netrc_file.write_text("machine eas.esac.esa.int login carol password secret\n")
    netrc_file.chmod(0o600)
    store = CredentialStore(file=tmp_path / "creds.netrc", home_netrc=netrc_file)
    assert store.get("euclid-esa") is None  # no host given
    creds = store.get("euclid-esa", host="eas.esac.esa.int")
    assert creds is not None
    assert (creds.username, creds.source) == ("carol", "~/.netrc")


def test_corrupt_file_raises_clear_error(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    store.file.write_text("this is not a netrc file\n")
    with pytest.raises(CredentialStoreError, match="Could not read credentials file"):
        store.get("gaia")


def test_delete(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    store.save("gaia", Credentials("bob", "pw"))
    store.save("mast", Credentials(token="tok"))
    assert store.delete("gaia") == [str(store.file)]
    assert store.get("gaia") is None
    assert store.get("mast") is not None
    assert store.delete("gaia") == []


def test_keyring_used_when_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeKeyring()
    monkeypatch.setattr(auth, "_usable_keyring", lambda: fake)
    store = file_store(tmp_path)
    assert store.save("eso", Credentials("alice", "pw")) == "keyring"
    assert not store.file.exists()
    creds = store.get("eso")
    assert creds is not None
    assert (creds.username, creds.password, creds.source) == ("alice", "pw", "keyring")
    assert store.delete("eso") == ["keyring"]
    assert fake.data == {}


def test_prefer_file_even_with_keyring(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "_usable_keyring", lambda: FakeKeyring())
    store = file_store(tmp_path)
    assert store.save("eso", Credentials("alice", "pw"), prefer="file") == str(store.file)


def test_prefer_keyring_without_one_fails(tmp_path: Path) -> None:
    with pytest.raises(CredentialStoreError, match="No system keyring"):
        file_store(tmp_path).save("eso", Credentials("alice", "pw"), prefer="keyring")


def test_default_file_from_env(isolated_credentials: Path) -> None:
    assert CredentialStore().file == isolated_credentials / "credentials.netrc"


# --- Archive login interface -----------------------------------------------------------


class PasswordArchive(Archive):
    """Stands in for e.g. an ESA TAP+ archive: user/password, login optional."""

    name = "pw-archive"
    auth_method = AuthMethod.PASSWORD
    auth_host = "login.example.org"
    auth_signup_url = "https://example.org/register"

    def __init__(self) -> None:
        self.calls: list[tuple[str | None, str | None]] = []
        self.logouts = 0

    def _login(self, credentials: Credentials) -> None:
        self.calls.append((credentials.username, credentials.password))
        if credentials.password != "right":
            raise ValueError("HTTP 401: Unauthorized\nlots of server detail")

    def _logout(self) -> None:
        self.logouts += 1

    def status(self) -> ArchiveStatus:
        return ArchiveStatus(self.name, True)

    def citation(self) -> str:
        return ""

    def coverage(self) -> Coverage:
        return AllSky()


class TokenArchive(PasswordArchive):
    """Stands in for MAST: API token, required."""

    name = "token-archive"
    auth_method = AuthMethod.TOKEN
    auth_required = True

    def _login(self, credentials: Credentials) -> None:
        self.calls.append((None, credentials.token))


@pytest.fixture
def clean_registry() -> Iterator[None]:
    classes, instances = dict(registry._classes), dict(registry._instances)
    yield
    registry._classes.clear()
    registry._classes.update(classes)
    registry._instances.clear()
    registry._instances.update(instances)


def test_login_with_given_credentials(tmp_path: Path) -> None:
    archive = PasswordArchive()
    archive.login(Credentials("bob", "right"))
    assert archive.logged_in
    assert archive.calls == [("bob", "right")]
    archive.logout()
    assert not archive.logged_in
    assert archive.logouts == 1


def test_login_from_store(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    store.save("pw-archive", Credentials("bob", "right"))
    archive = PasswordArchive()
    archive.login(store=store)
    assert archive.calls == [("bob", "right")]


def test_failed_login_is_actionable_and_hides_password(tmp_path: Path) -> None:
    archive = PasswordArchive()
    with pytest.raises(AuthenticationFailedError) as exc:
        archive.login(Credentials("bob", "wrong-secret"))
    message = str(exc.value)
    assert "Login to 'pw-archive' as 'bob' failed" in message
    assert "HTTP 401: Unauthorized" in message
    assert "lots of server detail" not in message
    assert "wrong-secret" not in message
    assert "agentic-astronomer login pw-archive" in message
    assert not archive.logged_in


def test_login_without_credentials_gives_hint(tmp_path: Path) -> None:
    with pytest.raises(AuthenticationRequiredError) as exc:
        PasswordArchive().login(store=file_store(tmp_path))
    message = str(exc.value)
    assert "agentic-astronomer login pw-archive" in message
    assert "AGENTIC_ASTRONOMER_PW_ARCHIVE_PASSWORD" in message
    assert "https://example.org/register" in message


def test_ensure_login_optional_continues_anonymously(tmp_path: Path) -> None:
    archive = PasswordArchive()
    archive.ensure_login(store=file_store(tmp_path))
    assert not archive.logged_in
    assert archive.calls == []


def test_ensure_login_uses_stored_credentials_once(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    store.save("pw-archive", Credentials("bob", "right"))
    archive = PasswordArchive()
    archive.ensure_login(store=store)
    archive.ensure_login(store=store)
    assert archive.calls == [("bob", "right")]


def test_ensure_login_required_raises(tmp_path: Path) -> None:
    with pytest.raises(AuthenticationRequiredError, match="API token"):
        TokenArchive().ensure_login(store=file_store(tmp_path))


def test_token_archive_rejects_password_only(tmp_path: Path) -> None:
    with pytest.raises(AuthenticationRequiredError, match="incomplete"):
        TokenArchive().login(Credentials("bob", "pw"))


def test_auth_status_never_shows_secrets(tmp_path: Path) -> None:
    store = file_store(tmp_path)
    archive = PasswordArchive()
    missing = archive.auth_status(store=store)
    assert missing["credentials_found"] is False
    assert "agentic-astronomer login" in missing["message"]
    store.save("pw-archive", Credentials("bob", "right"))
    found = archive.auth_status(store=store)
    assert found["credentials_found"] is True
    assert found["username"] == "bob"
    assert "right" not in str(found.values())
    assert "message" not in found


def test_describe_mentions_login() -> None:
    assert PasswordArchive().describe()["login"] == {"method": "password", "required": False}


def test_no_auth_archive_refuses_login() -> None:
    class Open(PasswordArchive):
        name = "open"
        auth_method = AuthMethod.NONE

    with pytest.raises(AuthenticationFailedError, match="does not use a login"):
        Open().login(Credentials("bob", "pw"))
    assert Open().auth_status() == {
        "archive": "open",
        "auth_method": "none",
        "message": "No login needed.",
    }


def test_missing_login_wrapper_is_reported() -> None:
    class Forgot(Archive):
        name = "forgot"
        auth_method = AuthMethod.PASSWORD

        def status(self) -> ArchiveStatus:
            return ArchiveStatus(self.name, True)

        def citation(self) -> str:
            return ""

        def coverage(self) -> Coverage:
            return AllSky()

    with pytest.raises(AuthenticationFailedError, match="NotImplementedError"):
        Forgot().login(Credentials("bob", "pw"))
