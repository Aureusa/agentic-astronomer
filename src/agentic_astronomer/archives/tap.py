"""Generic archive for standard IVOA TAP services, using pyvo.

Many archives are "a TAP service plus a table": subclass ``TapArchive`` and set the
class attributes; no code needed. Several endpoints (e.g. a primary archive and a
mirror) are tried in order, so a maintenance window at one does not stop queries.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from astropy.coordinates import SkyCoord
from astropy.table import Table

from agentic_astronomer.archives._common import (
    cone_adql,
    limit_adql,
    save_table,
    status_from_endpoints,
    validate_columns,
    validate_radius,
)
from agentic_astronomer.archives.base import Archive, ArchiveStatus, Capability
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.limits import DEFAULT_MAX_ROWS
from agentic_astronomer.core.results import TableResult


@dataclass(frozen=True)
class TapEndpoint:
    label: str
    """Short name shown to users, e.g. 'ESA' or 'AIP mirror'."""
    url: str


ServiceFactory = Callable[[str], Any]
"""url -> object with ``search(adql, maxrec=...)`` returning something with ``to_table()``."""


def _pyvo_service(url: str) -> Any:
    import pyvo

    return pyvo.dal.TAPService(url)


class TapArchive(Archive):
    """An archive served by one or more equivalent TAP endpoints."""

    capabilities = frozenset({Capability.CONE_SEARCH, Capability.ADQL})
    endpoints: ClassVar[tuple[TapEndpoint, ...]] = ()
    release: ClassVar[str | None] = None
    cone_table: ClassVar[str]
    ra_column: ClassVar[str] = "ra"
    dec_column: ClassVar[str] = "dec"
    default_columns: ClassVar[tuple[str, ...]] = ()
    extra_tables: ClassVar[dict[str, tuple[str, str]]] = {}
    """Other tables usable with ``cone_search(table=...)``: name -> (ra column, dec column).
    The default columns are used for them only if ``extra_tables_share_columns``."""
    extra_tables_share_columns: ClassVar[bool] = False

    def _cone_target(self, table: str | None) -> tuple[str, str, str, bool]:
        """(table, ra column, dec column, is_default) for a cone search."""
        if table is None or table == self.cone_table:
            return self.cone_table, self.ra_column, self.dec_column, True
        if table in self.extra_tables:
            ra, dec = self.extra_tables[table]
            return table, ra, dec, False
        options = ", ".join([self.cone_table, *self.extra_tables])
        raise InvalidQueryError(
            f"Archive '{self.name}' has no cone-searchable table {table!r}. "
            f"Use one of: {options}; or write an ADQL query."
        )

    def __init__(self, service_factory: ServiceFactory | None = None) -> None:
        self._factory = service_factory or _pyvo_service
        self._local = threading.local()  # one service (HTTP session) per thread

    @property
    def service_url(self) -> str | None:  # type: ignore[override]
        return self.endpoints[0].url if self.endpoints else None

    def status(self) -> ArchiveStatus:
        return status_from_endpoints(self, [(e.label, e.url) for e in self.endpoints])

    def _service(self, endpoint: TapEndpoint) -> Any:
        services: dict[str, Any] = self._local.__dict__.setdefault("services", {})
        if endpoint.url not in services:
            services[endpoint.url] = self._factory(endpoint.url)
        return services[endpoint.url]

    def run_adql(self, adql: str, max_rows: int) -> tuple[Table, TapEndpoint, list[str]]:
        """Run ``adql`` (limited to ``max_rows + 1`` rows), failing over between endpoints.

        Returns the table, the endpoint that answered, and notes about failovers.
        """
        from pyvo.dal.exceptions import DALFormatError, DALQueryError

        limited = limit_adql(adql, max_rows)
        failures: list[str] = []
        for endpoint in self.endpoints:
            try:
                result = self._service(endpoint).search(limited, maxrec=max_rows + 1)
                table = result.to_table()
            except DALQueryError as exc:
                raise InvalidQueryError(
                    f"{self.name} rejected the query: {short_message(exc, 300)}"
                ) from exc
            except DALFormatError:
                failures.append(
                    f"{endpoint.label} returned something that is not a VOTable "
                    "(often a maintenance page)"
                )
                continue
            except Exception as exc:
                failures.append(f"{endpoint.label}: {type(exc).__name__}: {short_message(exc)}")
                continue
            notes = []
            if failures:
                notes.append(
                    f"Served by {endpoint.label} ({endpoint.url}) because {'; '.join(failures)}."
                )
            return table, endpoint, notes
        raise ArchiveUnavailableError(
            f"Archive '{self.name}' is unavailable ({'; '.join(failures)}). "
            f"Try again later, or check archive_status('{self.name}')."
        )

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
        radius = validate_radius(radius_arcsec)
        target, ra_col, dec_col, is_default = self._cone_target(table)
        notes = list(self._require_coverage(coord, radius))
        self.ensure_login()
        if columns:
            cols = validate_columns(columns)
        else:
            shared = is_default or self.extra_tables_share_columns
            cols = list(self.default_columns) if shared else []
        adql = cone_adql(target, ra_col, dec_col, cols, coord, radius)
        table, endpoint, served = self.run_adql(adql, max_rows)
        params = {
            "ra_deg": float(coord.icrs.ra.deg),
            "dec_deg": float(coord.icrs.dec.deg),
            "radius_arcsec": radius,
            "table": target,
            "columns": cols,
            "max_rows": max_rows,
        }
        return save_table(
            self,
            table,
            kind="cone",
            params=params,
            query=limit_adql(adql, max_rows),
            max_rows=max_rows,
            coord=coord,
            out_dir=out_dir,
            service_url=endpoint.url,
            release=self.release,
            notes=notes + served,
        )

    def query(
        self,
        adql: str,
        *,
        max_rows: int = DEFAULT_MAX_ROWS,
        out_dir: Path | None = None,
    ) -> TableResult:
        if not adql or not adql.strip():
            raise InvalidQueryError("Empty ADQL query.")
        self.ensure_login()
        table, endpoint, served = self.run_adql(adql, max_rows)
        return save_table(
            self,
            table,
            kind="adql",
            params={"adql": adql.strip(), "max_rows": max_rows},
            query=limit_adql(adql, max_rows),
            max_rows=max_rows,
            out_dir=out_dir,
            service_url=endpoint.url,
            release=self.release,
            notes=served,
        )
