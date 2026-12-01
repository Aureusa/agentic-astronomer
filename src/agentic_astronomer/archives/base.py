"""The ``Archive`` interface every archive backend implements.

A backend declares which capabilities it supports and overrides only those methods;
the others raise ``CapabilityNotSupportedError`` with a pointer to what to do instead.
Coordinates arrive already parsed (ICRS ``SkyCoord``); results are written to disk and
returned as ``TableResult`` / ``ImageResult``, each with a provenance sidecar.

Every archive also declares its sky ``coverage()``, so a position outside the footprint
can be rejected with a clear message before any query runs.

Archives that need a login set ``auth_method`` and implement ``_login()``: a small
wrapper around that archive's own mechanism (astroquery's ``login``, a token header,
...). Callers always use ``login()`` / ``ensure_login()``, which find credentials the
same way for every archive (see ``core.auth``).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, ClassVar

from astropy.coordinates import SkyCoord

from agentic_astronomer.core.auth import AuthMethod, Credentials, CredentialStore, env_var_names
from agentic_astronomer.core.coverage import Coverage, CoverageCheck, CoverageStatus
from agentic_astronomer.core.errors import (
    AgenticAstronomerError,
    AuthenticationFailedError,
    AuthenticationRequiredError,
    CapabilityNotSupportedError,
    InvalidQueryError,
    OutsideCoverageError,
)
from agentic_astronomer.core.limits import DEFAULT_MAX_DOWNLOAD_MB, DEFAULT_MAX_ROWS
from agentic_astronomer.core.psf import PSFResult
from agentic_astronomer.core.results import DownloadResult, ImageResult, TableResult


class Capability(StrEnum):
    """What an archive can do."""

    CONE_SEARCH = "cone_search"
    CUTOUT = "cutout"
    ADQL = "adql"
    SPECTRA = "spectra"
    PRODUCTS = "products"
    PSF = "psf"


@dataclass(frozen=True)
class ArchiveStatus:
    """Result of a health check."""

    archive: str
    available: bool
    message: str = ""
    checked_utc: str = field(
        default_factory=lambda: (
            datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
        )
    )
    details: dict[str, Any] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "archive": self.archive,
            "available": self.available,
            "message": self.message,
            "checked_utc": self.checked_utc,
        }
        if self.details:
            out["details"] = self.details
        return out


class Archive(ABC):
    """Base class for archive backends.

    Subclasses set the class attributes and implement ``status()``, ``citation()`` and
    ``coverage()``, plus the methods matching their ``capabilities``.
    """

    name: ClassVar[str]
    """Registry key: lowercase, e.g. 'gaia' or 'euclid-esa'."""
    title: ClassVar[str] = ""
    """Human-readable name, e.g. 'ESA Gaia Archive'."""
    description: ClassVar[str] = ""
    capabilities: ClassVar[frozenset[Capability]] = frozenset()
    bands: ClassVar[tuple[str, ...]] = ()
    """Bands available for cutouts, if any."""
    service_url: ClassVar[str | None] = None

    auth_method: ClassVar[AuthMethod] = AuthMethod.NONE
    auth_required: ClassVar[bool] = False
    """True if nothing works without a login; False if login only unlocks extra data."""
    auth_host: ClassVar[str | None] = None
    """Login host, used to find an entry in ~/.netrc (e.g. 'eas.esac.esa.int')."""
    auth_signup_url: ClassVar[str | None] = None
    """Where a person registers for an account or creates a token."""

    _logged_in_as: str | None = None

    @abstractmethod
    def status(self) -> ArchiveStatus:
        """Check whether the service is reachable. Must not raise for a down service."""

    @abstractmethod
    def citation(self) -> str:
        """Citation / acknowledgement text required when using this archive's data."""

    @abstractmethod
    def coverage(self) -> Coverage:
        """The sky area this archive's data spans.

        Return the same object on every call (e.g. build it once in ``__init__``), so a
        ``MOCCoverage`` is downloaded and parsed only once per process.
        """

    def check_coverage(self, coord: SkyCoord, radius_arcsec: float = 0.0) -> CoverageCheck:
        """Is ``coord`` (plus a cone of ``radius_arcsec``) inside this archive's footprint?"""
        result = self.coverage().check(coord, radius_arcsec)
        return replace(result, archive=self.name, message=f"{self.name}: {result.message}")

    def _require_coverage(self, coord: SkyCoord, radius_arcsec: float = 0.0) -> tuple[str, ...]:
        """Raise ``OutsideCoverageError`` if outside; return notes worth passing on.

        Data methods call this before querying, so an empty answer is explained instead
        of silently returned. Partial or unknown coverage only produces a note.
        """
        check = self.check_coverage(coord, radius_arcsec)
        if check.status is CoverageStatus.OUTSIDE:
            raise OutsideCoverageError(check.message)
        if check.status is CoverageStatus.PARTIAL:
            return (check.message,)
        if check.status is CoverageStatus.UNKNOWN and self.coverage().kind != "pointed":
            return (check.message,)
        return ()

    # Authentication

    def _login(self, credentials: Credentials) -> None:
        """Log in with ``credentials``; raise on failure. Override in archives that need it.

        Keep it small: call the archive's own login (e.g. ``Euclid.login(user=...,
        password=...)``). Any exception is turned into ``AuthenticationFailedError``.
        """
        raise NotImplementedError(f"{type(self).__name__} sets auth_method but has no _login")

    def _logout(self) -> None:  # noqa: B027 (optional hook, empty by default)
        """Override if the archive keeps a server-side session."""

    @property
    def logged_in(self) -> bool:
        return self._logged_in_as is not None

    def login(
        self, credentials: Credentials | None = None, *, store: CredentialStore | None = None
    ) -> None:
        """Log in with the given credentials, or the stored ones (see ``core.auth``)."""
        if self.auth_method is AuthMethod.NONE:
            raise AuthenticationFailedError(f"Archive '{self.name}' does not use a login.")
        creds = credentials or (store or CredentialStore()).get(self.name, host=self.auth_host)
        if creds is None or not creds.satisfies(self.auth_method):
            raise AuthenticationRequiredError(self._login_hint(found=creds is not None))
        try:
            self._login(creds)
        except AgenticAstronomerError:
            raise
        except Exception as exc:
            who = f" as '{creds.username}'" if creds.username else ""
            detail = (str(exc).strip().splitlines() or [""])[0][:200]
            raise AuthenticationFailedError(
                f"Login to '{self.name}'{who} failed ({type(exc).__name__}: {detail}). "
                f"If the credentials are wrong, a person should re-run "
                f"`agentic-astronomer login {self.name}` in a terminal "
                f"(credentials came from: {creds.source})."
            ) from exc
        self._logged_in_as = creds.username or "token"

    def logout(self) -> None:
        if self.logged_in:
            try:
                self._logout()
            finally:
                self._logged_in_as = None

    def ensure_login(self, *, store: CredentialStore | None = None) -> None:
        """Log in if needed and possible. Data methods call this first.

        Raises ``AuthenticationRequiredError`` only when the archive cannot be used
        anonymously and no credentials are stored; otherwise continues anonymously.
        """
        if self.auth_method is AuthMethod.NONE or self.logged_in:
            return
        creds = (store or CredentialStore()).get(self.name, host=self.auth_host)
        if creds is not None and creds.satisfies(self.auth_method):
            self.login(creds)
        elif self.auth_required:
            raise AuthenticationRequiredError(self._login_hint(found=creds is not None))

    def auth_status(self, *, store: CredentialStore | None = None) -> dict[str, Any]:
        """Login state, safe to show to a model (never includes secrets)."""
        out: dict[str, Any] = {"archive": self.name, "auth_method": self.auth_method.value}
        if self.auth_method is AuthMethod.NONE:
            out["message"] = "No login needed."
            return out
        creds = (store or CredentialStore()).get(self.name, host=self.auth_host)
        ready = creds is not None and creds.satisfies(self.auth_method)
        out.update(
            {
                "auth_required": self.auth_required,
                "logged_in": self.logged_in,
                "credentials_found": ready,
                "credentials_source": creds.source if creds else None,
                "username": creds.username if creds else None,
            }
        )
        if not ready:
            out["message"] = self._login_hint(found=creds is not None)
        return out

    def _login_hint(self, *, found: bool) -> str:
        names = env_var_names(self.name)
        what = "an API token" if self.auth_method is AuthMethod.TOKEN else "a username and password"
        env = (
            names["token"]
            if self.auth_method is AuthMethod.TOKEN
            else f"{names['username']} and {names['password']}"
        )
        problem = "The stored credentials are incomplete" if found else "No credentials found"
        need = (
            f"needs {what}"
            if self.auth_required
            else f"needs {what} for non-public data (public data works without a login)"
        )
        hint = (
            f"{problem} for archive '{self.name}', which {need}. "
            f"A person (not the agent) should run `agentic-astronomer login {self.name}` "
            f"in a terminal, or set {env}."
        )
        if self.auth_signup_url:
            hint += f" Get an account or token at {self.auth_signup_url}."
        return hint

    # Capabilities: override the ones listed in ``capabilities``.

    def cone_search(
        self,
        coord: SkyCoord,
        radius_arcsec: float,
        *,
        columns: list[str] | None = None,
        max_rows: int = DEFAULT_MAX_ROWS,
        out_dir: Path | None = None,
        table: str | None = None,
    ) -> TableResult:
        """Catalogue sources within ``radius_arcsec`` of ``coord``.

        ``table`` selects another catalogue where the archive has several (e.g. a VizieR
        catalogue ID, or a Euclid Deep-field table); ``None`` uses the archive's default.
        """
        raise self._unsupported(Capability.CONE_SEARCH)

    def cutout(
        self,
        coord: SkyCoord,
        size_arcsec: float,
        *,
        band: str | None = None,
        out_dir: Path | None = None,
    ) -> ImageResult:
        """Square image cutout of side ``size_arcsec`` centred on ``coord``."""
        raise self._unsupported(Capability.CUTOUT)

    def query(
        self,
        adql: str,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
        out_dir: Path | None = None,
    ) -> TableResult:
        """Run an ADQL query."""
        raise self._unsupported(Capability.ADQL)

    def search_products(
        self,
        coord: SkyCoord,
        radius_arcsec: float,
        *,
        filters: dict[str, Any] | None = None,
        max_rows: int = DEFAULT_MAX_ROWS,
        out_dir: Path | None = None,
    ) -> TableResult:
        """Observations / data products near ``coord``; the table has a product ID column."""
        raise self._unsupported(Capability.PRODUCTS)

    def download_product(
        self,
        product_id: str,
        *,
        max_mb: float = DEFAULT_MAX_DOWNLOAD_MB,
        out_dir: Path | None = None,
    ) -> DownloadResult:
        """Download a product found with ``search_products``, refusing if over ``max_mb``."""
        raise self._unsupported(Capability.PRODUCTS)

    def psf(
        self,
        coord: SkyCoord,
        *,
        band: str | None = None,
        size_px: int | None = None,
        method: str = "auto",
        out_dir: Path | None = None,
    ) -> PSFResult:
        """PSF at ``coord`` in ``band``: an odd ``size_px`` square, sum 1, peak centred.

        ``method``: ``'model'`` (the survey's own PSF model or a published library),
        ``'empirical'`` (built here from isolated Gaia stars in a cutout of the field) or
        ``'auto'`` (model if the archive has one, else empirical). This default handles
        ``'empirical'`` / ``'auto'`` for every archive with cutouts.
        """
        if method not in ("auto", "model", "empirical"):
            raise InvalidQueryError("method must be 'auto', 'model' or 'empirical'.")
        if method == "model" or Capability.CUTOUT not in self.capabilities:
            raise self._unsupported(Capability.PSF)
        from agentic_astronomer.core.psf_empirical import empirical_psf

        return empirical_psf(self, coord, band=band, size_px=size_px, out_dir=out_dir)

    # Helpers

    def supports(self, capability: Capability | str) -> bool:
        return Capability(capability) in self.capabilities

    def describe(self) -> dict[str, Any]:
        """Short description for ``list_archives``."""
        out: dict[str, Any] = {
            "name": self.name,
            "title": self.title or self.name,
            "capabilities": sorted(c.value for c in self.capabilities),
        }
        if self.description:
            out["description"] = self.description
        if self.bands:
            out["bands"] = list(self.bands)
        out["coverage"] = self.coverage().describe()
        if self.auth_method is not AuthMethod.NONE:
            out["login"] = {"method": self.auth_method.value, "required": self.auth_required}
        return out

    def _unsupported(self, capability: Capability) -> CapabilityNotSupportedError:
        offered = ", ".join(sorted(c.value for c in self.capabilities)) or "none"
        return CapabilityNotSupportedError(
            f"Archive '{self.name}' does not support {capability.value}. "
            f"It supports: {offered}. Use list_archives to find one that does."
        )
