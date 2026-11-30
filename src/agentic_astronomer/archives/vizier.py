"""VizieR: cone searches in any of its ~25,000 catalogues, via astroquery.vizier.

The catalogue is chosen with ``cone_search(table="I/355/gaiadr3")``. Servers are tried
in order (CDS Strasbourg, then the CfA mirror). Coverage is checked per catalogue with
its MOC from the CDS MOCServer (``CDS/<catalogue id>``).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from agentic_astronomer.archives._common import save_table, validate_columns, validate_radius
from agentic_astronomer.archives.base import Archive, ArchiveStatus, Capability
from agentic_astronomer.archives.registry import register
from agentic_astronomer.core.coverage import (
    AllSky,
    Coverage,
    CoverageStatus,
    MOCCoverage,
    mocserver_record,
)
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    OutsideCoverageError,
    short_message,
)
from agentic_astronomer.core.limits import DEFAULT_MAX_ROWS
from agentic_astronomer.core.results import TableResult

SERVERS = ("vizier.cds.unistra.fr", "vizier.cfa.harvard.edu")
_COVERAGE = AllSky("all sky; each catalogue has its own footprint (checked per query)")

QueryFn = Callable[..., Any]
"""(server, catalog, coord, radius, columns, row_limit) -> astroquery TableList."""


def _astroquery_vizier(
    server: str,
    catalog: str,
    coord: SkyCoord,
    radius_arcsec: float,
    columns: list[str],
    row_limit: int,
) -> Any:
    from astroquery.vizier import Vizier

    vizier = Vizier(columns=columns, row_limit=row_limit, timeout=60)
    vizier.VIZIER_SERVER = server
    return vizier.query_region(coord, radius=radius_arcsec * u.arcsec, catalog=catalog)


@register
class VizieR(Archive):
    name = "vizier"
    title = "VizieR (CDS)"
    description = (
        "Cone search in any VizieR catalogue; pass the catalogue ID as table, e.g. "
        "'I/355/gaiadr3' (Gaia DR3), 'II/246/out' (2MASS), 'II/328/allwise' (AllWISE). "
        "Rows are sorted by distance (_r, arcmin)."
    )
    capabilities = frozenset({Capability.CONE_SEARCH})
    service_url = f"https://{SERVERS[0]}/viz-bin/"

    def __init__(self, query_fn: QueryFn | None = None) -> None:
        self._query = query_fn or _astroquery_vizier
        self._coverages: dict[str, Coverage] = {}

    def coverage(self) -> Coverage:
        return _COVERAGE

    def catalogue_coverage(self, catalog: str) -> Coverage:
        if catalog not in self._coverages:
            self._coverages[catalog] = MOCCoverage.from_mocserver(
                f"CDS/{catalog}", f"VizieR catalogue {catalog}"
            )
        return self._coverages[catalog]

    def citation(self) -> str:
        return (
            "This research has made use of the VizieR catalogue access tool, CDS, "
            "Strasbourg Astronomical Observatory, France (DOI: 10.26093/cds/vizier). The "
            "original description of the VizieR service was published in Ochsenbein, Bauer "
            "& Marcout (2000), A&AS 143, 23. Also cite the paper of each catalogue used."
        )

    def status(self) -> ArchiveStatus:
        details: dict[str, Any] = {}
        for server in SERVERS:
            url = f"https://{server}/viz-bin/votable?-source=I/239/hip_main&-out.max=1"
            try:
                response = requests.get(url, timeout=15)
                ok = response.ok and "votable" in response.headers.get("content-type", "")
                message = "available" if ok else f"HTTP {response.status_code}"
            except requests.RequestException as exc:
                ok, message = False, f"unreachable ({type(exc).__name__})"
            details[server] = {"available": ok, "message": message}
        up = [s for s, d in details.items() if d["available"]]
        message = (
            "available"
            if len(up) == len(SERVERS)
            else (
                f"Available via {', '.join(up)}."
                if up
                else "No VizieR server reachable; try later."
            )
        )
        return ArchiveStatus(self.name, bool(up), message, details=details)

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
        if not table or not table.strip():
            raise InvalidQueryError(
                "VizieR needs a catalogue: pass table='<catalogue ID>', e.g. 'I/355/gaiadr3' "
                "(Gaia DR3), 'II/246/out' (2MASS) or 'II/328/allwise' (AllWISE)."
            )
        catalog = table.strip()
        radius = validate_radius(radius_arcsec)
        notes = list(self._require_coverage(coord, radius))

        check = self.catalogue_coverage(catalog).check(coord, radius)
        if check.status is CoverageStatus.OUTSIDE:
            raise OutsideCoverageError(f"vizier {catalog}: {check.message}")
        if check.status is CoverageStatus.PARTIAL:
            notes.append(check.message)

        cols = (validate_columns(columns) if columns else ["*"]) + ["+_r"]
        tables, server, failures = None, None, []
        for server in SERVERS:
            try:
                tables = self._query(server, catalog, coord.icrs, radius, cols, max_rows + 1)
                break
            except (requests.RequestException, ConnectionError, TimeoutError) as exc:
                failures.append(f"{server}: {type(exc).__name__}: {short_message(exc)}")
        if tables is None:
            raise ArchiveUnavailableError(
                f"No VizieR server answered ({'; '.join(failures)}). Try again later."
            )
        if failures:
            notes.append(f"Served by {server} because {'; '.join(failures)}.")

        if len(tables) == 0:
            result_table = Table()
            if self._unknown_catalogue(catalog):
                notes.append(
                    f"'{catalog}' is not a known VizieR table ID; check it (e.g. "
                    "'I/355/gaiadr3', with the table name after the catalogue number)."
                )
        else:
            result_table = tables[0]
            if len(tables) > 1:
                notes.append(
                    f"The catalogue has {len(tables)} tables; returned {tables.keys()[0]}. "
                    f"Pass one of {list(tables.keys())} as table to choose."
                )
        params = {
            "ra_deg": float(coord.icrs.ra.deg),
            "dec_deg": float(coord.icrs.dec.deg),
            "radius_arcsec": radius,
            "table": catalog,
            "columns": cols,
            "max_rows": max_rows,
        }
        return save_table(
            self,
            result_table,
            kind="cone",
            params=params,
            query={"service": "astroquery.vizier.query_region", **params},
            max_rows=max_rows,
            coord=coord,
            out_dir=out_dir,
            service_url=f"https://{server}/viz-bin/",
            release=catalog,
            notes=notes,
        )

    @staticmethod
    def _unknown_catalogue(catalog: str) -> bool:
        try:
            return mocserver_record(f"CDS/{catalog}") is None
        except ArchiveUnavailableError:
            return False
