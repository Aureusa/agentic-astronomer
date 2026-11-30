"""Credentials for archives that need a login, stored and found the same way for all.

Archives log in differently (ESA TAP+ takes user/password, ESO exchanges them for a
token, MAST takes an API token, LOFAR has its own services). Each archive wraps its own
mechanism in ``Archive._login``; this module only finds and stores the credentials.

Credentials are looked up in this order, first hit wins:

1. Environment: ``AGENTIC_ASTRONOMER_<ARCHIVE>_USERNAME`` / ``_PASSWORD`` / ``_TOKEN``
   (archive name upper-cased, ``-`` -> ``_``; e.g. ``AGENTIC_ASTRONOMER_EUCLID_ESA_PASSWORD``).
2. The system keyring, when a real backend exists (macOS Keychain, Windows Credential
   Locker, Secret Service). Headless HPC nodes usually have none.
3. Our own netrc-format file, ``~/.config/agentic-astronomer/credentials.netrc`` (mode
   0600; override with ``AGENTIC_ASTRONOMER_CREDENTIALS``), keyed by archive name.
4. ``~/.netrc`` (read only), keyed by the archive's host, so existing entries are reused.

Secrets never appear in reprs, summaries, logs or MCP tool arguments. People store them
with ``agentic-astronomer login <archive>``, which prompts in the terminal.
"""

from __future__ import annotations

import netrc
import os
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from agentic_astronomer.core.errors import CredentialStoreError

ENV_PREFIX = "AGENTIC_ASTRONOMER_"
CREDENTIALS_ENV_VAR = "AGENTIC_ASTRONOMER_CREDENTIALS"
DEFAULT_CREDENTIALS_FILE = Path("~/.config/agentic-astronomer/credentials.netrc")
KEYRING_SERVICE_PREFIX = "agentic-astronomer:"
TOKEN_LOGIN = "__token__"
"""Login name used to store a bare API token in netrc/keyring (as PyPI does)."""


class AuthMethod(StrEnum):
    """How an archive authenticates."""

    NONE = "none"
    PASSWORD = "password"
    """Username (or e-mail) + password."""
    TOKEN = "token"
    """An API token generated on the archive's website (e.g. MAST)."""


@dataclass(frozen=True)
class Credentials:
    """A username/password pair and/or an API token. Secrets are hidden from repr."""

    username: str | None = None
    password: str | None = field(default=None, repr=False)
    token: str | None = field(default=None, repr=False)
    source: str = "given"
    """Where they were found: 'env', 'keyring', 'file', '~/.netrc' or 'given'."""

    def satisfies(self, method: AuthMethod) -> bool:
        if method is AuthMethod.PASSWORD:
            return bool(self.username and self.password)
        if method is AuthMethod.TOKEN:
            return bool(self.token)
        return True

    def summary(self) -> dict[str, Any]:
        """Safe to show to a model or log: never includes the secrets."""
        return {
            "username": self.username,
            "has_password": bool(self.password),
            "has_token": bool(self.token),
            "source": self.source,
        }


def env_var_names(archive: str) -> dict[str, str]:
    """Environment variable names for an archive, e.g. for 'euclid-esa'."""
    stem = ENV_PREFIX + re.sub(r"[^A-Za-z0-9]", "_", archive).upper()
    return {
        "username": f"{stem}_USERNAME",
        "password": f"{stem}_PASSWORD",
        "token": f"{stem}_TOKEN",
    }


def default_credentials_file() -> Path:
    env = os.environ.get(CREDENTIALS_ENV_VAR)
    return Path(env).expanduser() if env else DEFAULT_CREDENTIALS_FILE.expanduser()


# --- netrc reading / writing ----------------------------------------------------------


def _netrc_quote(value: str) -> str:
    if value and not re.search(r'[\s"\\#]', value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _read_netrc(path: Path) -> dict[str, tuple[str, str]]:
    """machine -> (login, password). Missing file -> empty."""
    if not path.is_file():
        return {}
    try:
        parsed = netrc.netrc(str(path))
    except (netrc.NetrcParseError, OSError) as exc:
        raise CredentialStoreError(f"Could not read credentials file {path}: {exc}") from exc
    return {
        host: (login or "", password or "") for host, (login, _, password) in parsed.hosts.items()
    }


def _write_netrc(path: Path, entries: dict[str, tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# agentic-astronomer credentials (netrc format). Keep this file private (mode 600).",
    ]
    for machine in sorted(entries):
        login, password = entries[machine]
        lines.append(
            f"machine {_netrc_quote(machine)} login {_netrc_quote(login)} "
            f"password {_netrc_quote(password)}"
        )
    # Create with 0600 from the start so the secret is never world-readable.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)


# --- keyring ------------------------------------------------------------------------


def _usable_keyring() -> Any | None:
    """The keyring module if a real backend is configured, else None."""
    try:
        import keyring
        from keyring.backends import fail
    except ImportError:
        return None
    try:
        backend = keyring.get_keyring()
    except Exception:
        return None
    if isinstance(backend, fail.Keyring):
        return None
    if type(backend).__name__ == "ChainerBackend" and not getattr(backend, "backends", None):
        return None
    return keyring


class CredentialStore:
    """Finds, saves and deletes credentials for archives (see module docstring)."""

    def __init__(
        self,
        *,
        file: str | Path | None = None,
        home_netrc: str | Path | None = "~/.netrc",
        use_keyring: bool = True,
    ) -> None:
        self.file = Path(file).expanduser() if file is not None else default_credentials_file()
        self.home_netrc = Path(home_netrc).expanduser() if home_netrc is not None else None
        self.use_keyring = use_keyring

    def _keyring(self) -> Any | None:
        return _usable_keyring() if self.use_keyring else None

    @property
    def keyring_available(self) -> bool:
        return self._keyring() is not None

    # Lookup

    def get(self, archive: str, *, host: str | None = None) -> Credentials | None:
        """The first credentials found for ``archive``, or ``None``."""
        for finder in (self._from_env, self._from_keyring, self._from_file):
            creds = finder(archive)
            if creds is not None:
                return creds
        return self._from_home_netrc(host)

    def _from_env(self, archive: str) -> Credentials | None:
        names = env_var_names(archive)
        values = {k: os.environ.get(v) or None for k, v in names.items()}
        if not any(values.values()):
            return None
        return Credentials(values["username"], values["password"], values["token"], "env")

    def _from_keyring(self, archive: str) -> Credentials | None:
        kr = self._keyring()
        if kr is None:
            return None
        service = KEYRING_SERVICE_PREFIX + archive
        try:
            username = kr.get_password(service, "username")
            password = kr.get_password(service, username) if username else None
            token = kr.get_password(service, TOKEN_LOGIN)
        except Exception:
            return None
        if not (username or token):
            return None
        return Credentials(username, password, token, "keyring")

    def _from_file(self, archive: str) -> Credentials | None:
        entries = _read_netrc(self.file)
        creds = self._from_entries(entries, archive, "file")
        return creds

    def _from_home_netrc(self, host: str | None) -> Credentials | None:
        if not host or self.home_netrc is None:
            return None
        try:
            entries = _read_netrc(self.home_netrc)
        except CredentialStoreError:
            return None
        return self._from_entries(entries, host, "~/.netrc")

    @staticmethod
    def _from_entries(
        entries: dict[str, tuple[str, str]], machine: str, source: str
    ) -> Credentials | None:
        user = entries.get(machine)
        token = entries.get(f"{machine}.token")
        if user is None and token is None:
            return None
        username, password = user if user else (None, None)
        return Credentials(username or None, password or None, token[1] if token else None, source)

    # Saving / deleting

    def save(self, archive: str, credentials: Credentials, *, prefer: str = "auto") -> str:
        """Store credentials; returns where ('keyring' or the file path).

        ``prefer``: 'auto' (keyring if available, else file), 'keyring' or 'file'.
        """
        if prefer not in {"auto", "keyring", "file"}:
            raise ValueError(f"prefer must be auto, keyring or file, got {prefer!r}")
        kr = self._keyring()
        if prefer == "keyring" and kr is None:
            raise CredentialStoreError(
                "No system keyring is available on this machine (common on HPC nodes). "
                "Use the credentials file instead (the default)."
            )
        if kr is not None and prefer in {"auto", "keyring"}:
            service = KEYRING_SERVICE_PREFIX + archive
            if credentials.username and credentials.password:
                kr.set_password(service, "username", credentials.username)
                kr.set_password(service, credentials.username, credentials.password)
            if credentials.token:
                kr.set_password(service, TOKEN_LOGIN, credentials.token)
            return "keyring"
        entries = _read_netrc(self.file)
        if credentials.username and credentials.password:
            entries[archive] = (credentials.username, credentials.password)
        if credentials.token:
            entries[f"{archive}.token"] = (TOKEN_LOGIN, credentials.token)
        _write_netrc(self.file, entries)
        return str(self.file)

    def delete(self, archive: str) -> list[str]:
        """Remove stored credentials (keyring and file); returns where they were removed."""
        removed: list[str] = []
        kr = self._keyring()
        if kr is not None:
            service = KEYRING_SERVICE_PREFIX + archive
            try:
                username = kr.get_password(service, "username")
                for key in filter(None, ("username", username, TOKEN_LOGIN)):
                    if kr.get_password(service, key) is not None:
                        kr.delete_password(service, key)
                        if "keyring" not in removed:
                            removed.append("keyring")
            except Exception:
                pass
        entries = _read_netrc(self.file)
        keys = [k for k in (archive, f"{archive}.token") if k in entries]
        if keys:
            for key in keys:
                del entries[key]
            _write_netrc(self.file, entries)
            removed.append(str(self.file))
        return removed
