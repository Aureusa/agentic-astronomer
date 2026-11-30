"""Euclid at the ESA Euclid Science Archive: DR1 (default) and Q1.

- Catalogues (cone search, ADQL) go through the archive's standard TAP service with
  pyvo. astroquery's ``Euclid.launch_job`` logs and swallows errors (returns ``None``),
  so it cannot tell a bad query from an outage.
- Cutouts and login use astroquery's ``Euclid`` client (cutout service).

Releases (verified against the archive's TAP_SCHEMA, 2026-11-30):

- DR1 (DR1-Foundation, released 2026-11-12), schema ``dr1``. The MER catalogue is split:
  ``mer_catalogue_wide_survey`` (the Wide Survey, ~888 M rows) is used for cone
  searches; ``mer_catalogue_{wide_mode,deep_mode,deep_survey,deep_visits}`` hold the
  Deep and calibration fields in other processing modes (query them with ADQL).
- Q1 (2025), schema ``q1``, catalogue ``q1.mer_catalogue``.

astroquery's default table for the public environment, ``catalogue.mer_catalogue``,
no longer exists, so tables are always named explicitly here.
"""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.archives._common import finish_image
from agentic_astronomer.archives.base import Capability
from agentic_astronomer.archives.registry import register
from agentic_astronomer.archives.tap import ServiceFactory, TapArchive, TapEndpoint
from agentic_astronomer.core.auth import AuthMethod, Credentials
from agentic_astronomer.core.coverage import Coverage, MOCCoverage
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    AuthenticationFailedError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.limits import DEFAULT_MAX_CUTOUT_ARCSEC
from agentic_astronomer.core.output import output_path
from agentic_astronomer.core.results import ImageResult

TAP_URL = "https://eas.esac.esa.int/tap-server/tap"
CUTOUT_ATTEMPTS = 3
CUTOUT_RETRY_WAIT_S = 5.0
_CUTOUT_LOCK = threading.Lock()
"""One cutout request at a time per process: the ESA cutout service returns other
requests' cutouts when called concurrently (7 of 40 wrong with 4 parallel requests, Nov
2026), and sometimes answers HTTP 200 with an empty body."""

BANDS: dict[str, tuple[str, str]] = {
    # band name -> (filter_name in mosaic_product, instrument for the cutout service)
    "VIS": ("VIS", "VIS"),
    "NIR_Y": ("NIR_Y", "NISP"),
    "NIR_J": ("NIR_J", "NISP"),
    "NIR_H": ("NIR_H", "NISP"),
}
BAND_ALIASES = {
    "Y": "NIR_Y",
    "J": "NIR_J",
    "H": "NIR_H",
    "IE": "VIS",
    "YE": "NIR_Y",
    "JE": "NIR_J",
    "HE": "NIR_H",
}


def normalise_band(band: str | None) -> str:
    key = (band or "VIS").strip().upper().replace("-", "_")
    key = BAND_ALIASES.get(key, key)
    if key not in BANDS:
        raise InvalidQueryError(
            f"Unknown Euclid band {band!r}. Use one of: {', '.join(BANDS)} "
            "(Y, J, H are accepted as short forms)."
        )
    return key


@dataclass(frozen=True)
class EuclidRelease:
    key: str
    label: str
    schema: str
    catalogue_table: str
    mosaic_table: str
    doi: str
    year: int
    other_catalogues: tuple[str, ...] = ()


DR1 = EuclidRelease(
    key="dr1",
    label="Euclid DR1",
    schema="dr1",
    catalogue_table="dr1.mer_catalogue_wide_survey",
    mosaic_table="dr1.mosaic_product",
    doi="https://doi.org/10.57780/esa-d079c51",
    year=2026,
    other_catalogues=(
        "dr1.mer_catalogue_wide_mode",
        "dr1.mer_catalogue_deep_mode",
        "dr1.mer_catalogue_deep_survey",
        "dr1.mer_catalogue_deep_visits",
    ),
)
Q1 = EuclidRelease(
    key="q1",
    label="Euclid Q1",
    schema="q1",
    catalogue_table="q1.mer_catalogue",
    mosaic_table="q1.mosaic_product",
    doi="https://doi.org/10.57780/esa-2853f3b",
    year=2025,
)


def stc_polygon(stc_s: str) -> SkyCoord:
    """Vertices of an ``stc_s`` string such as 'Polygon J2000 ra1 dec1 ra2 dec2 ...'."""
    values = [float(v) for v in str(stc_s).split("J2000", 1)[1].split()]
    return SkyCoord(np.array(values[0::2]) * u.deg, np.array(values[1::2]) * u.deg)


def polygon_contains(stc_s: str, coord: SkyCoord) -> bool:
    """Is ``coord`` inside the ``stc_s`` polygon? (MOC at ~13 arcsec resolution.)"""
    from mocpy import MOC

    moc = MOC.from_polygon_skycoord(stc_polygon(stc_s), max_depth=14)
    return bool(moc.contains_skycoords(coord.icrs)[0])


def build_footprint_moc(
    tables: tuple[str, ...],
    *,
    filter_name: str = "VIS",
    max_depth: int = 10,
    tap_url: str = TAP_URL,
) -> Path:
    """MOC of a release: the union of the outlines in ``tables`` (MER tiles and observation
    stacks), as a temp FITS file. Used for DR1 until a DR1 MOC is published. Takes a few
    seconds; the result is cached.

    Observation stacks matter: some areas have stacks but no MER tile (e.g. the core of
    M81, whose MER tile 102160785 is missing from DR1-Foundation).
    """
    import pyvo
    from mocpy import MOC

    service = pyvo.dal.TAPService(tap_url)
    polygons: list[SkyCoord] = []
    for table_name in tables:
        table = service.search(
            f"SELECT stc_s FROM {table_name} WHERE filter_name = '{filter_name}'",
            maxrec=1_000_000,
        ).to_table()
        polygons.extend(stc_polygon(stc) for stc in table["stc_s"])
    if not polygons:
        raise ArchiveUnavailableError(f"No outlines found in {', '.join(tables)}")
    mocs = MOC.from_polygons(polygons, max_depth=max_depth)
    moc = mocs[0].union(*mocs[1:]) if len(mocs) > 1 else mocs[0]
    fd, name = tempfile.mkstemp(suffix=".fits")
    os.close(fd)
    moc.save(name, format="fits", overwrite=True)
    return Path(name)


def _validate_cutout(path: Path, coord: SkyCoord, size_arcsec: float) -> str | None:
    """Why a downloaded cutout is unusable (empty, unreadable, wrong position), or None."""
    from agentic_astronomer.archives._common import check_centre

    if not path.exists() or path.stat().st_size == 0:
        return "empty response"
    try:
        result = ImageResult.from_fits(path)
    except Exception as exc:
        return f"unreadable FITS ({type(exc).__name__})"
    try:
        check_centre(result, coord, size_arcsec)
    except ArchiveUnavailableError:
        return "cutout of the wrong position"
    return None


class EuclidArchive(TapArchive):
    """Shared implementation; subclasses pick a release."""

    euclid_release: ClassVar[EuclidRelease]
    capabilities = frozenset({Capability.CONE_SEARCH, Capability.CUTOUT, Capability.ADQL})
    bands = tuple(BANDS)
    endpoints = (TapEndpoint("ESA Euclid Science Archive", TAP_URL),)
    ra_column = "right_ascension"
    dec_column = "declination"
    default_columns = (
        "object_id",
        "right_ascension",
        "declination",
        "flux_vis_psf",
        "fluxerr_vis_psf",
        "flux_y_templfit",
        "flux_j_templfit",
        "flux_h_templfit",
        "fluxerr_h_templfit",
        "point_like_prob",
        "spurious_flag",
        "det_quality_flag",
        "vis_det",
        "kron_radius",
        "ellipticity",
        "segmentation_area",
        "mumax_minus_mag",
    )
    max_cutout_arcsec: ClassVar[float] = DEFAULT_MAX_CUTOUT_ARCSEC
    extra_tables_share_columns = True  # verified: all DR1 MER tables have the 17 defaults

    @property
    def extra_tables(self) -> dict[str, tuple[str, str]]:  # type: ignore[override]
        return {t: ("right_ascension", "declination") for t in self.euclid_release.other_catalogues}

    auth_method = AuthMethod.PASSWORD
    auth_required = False
    auth_host = "eas.esac.esa.int"
    auth_signup_url = "https://eas.esac.esa.int/sas/"

    def __init__(
        self,
        *,
        client: Any = None,
        service_factory: ServiceFactory | None = None,
        coverage: Coverage | None = None,
    ) -> None:
        super().__init__(service_factory)
        self._client = client  # injected (tests): shared by all threads
        # astroquery clients are not thread-safe (parallel batch workers got each other's
        # cutouts), so each thread gets its own; a login is replayed on new clients.
        self._local = threading.local()
        self._credentials: Credentials | None = None
        self._coverage = coverage or self._default_coverage()

    # Release-specific bits

    @classmethod
    def _default_coverage(cls) -> Coverage:
        raise NotImplementedError

    @property
    def release(self) -> str:  # type: ignore[override]
        return self.euclid_release.label

    @property
    def cone_table(self) -> str:  # type: ignore[override]
        return self.euclid_release.catalogue_table

    def coverage(self) -> Coverage:
        return self._coverage

    def citation(self) -> str:
        r = self.euclid_release
        return (
            f"This work has made use of the {r.label} data from the Euclid mission of the "
            f"European Space Agency (ESA), {r.year}, {r.doi}. Please also cite the "
            f"{r.label} papers describing the data products used."
        )

    # astroquery client (cutouts, login)

    @property
    def client(self) -> Any:
        """This thread's astroquery Euclid client (created on first use)."""
        if self._client is not None:
            return self._client
        client = getattr(self._local, "client", None)
        if client is None:
            from astroquery.esa.euclid import EuclidClass

            client = EuclidClass(environment="PDR")
            if self._credentials is not None:
                client.login(user=self._credentials.username, password=self._credentials.password)
            self._local.client = client
        return client

    def _login(self, credentials: Credentials) -> None:
        # astroquery logs login failures instead of raising, so check the result.
        self.client.login(user=credentials.username, password=credentials.password)
        if getattr(self.client, "_TapPlus__isLoggedIn", True) is False:
            raise AuthenticationFailedError(
                f"Login to '{self.name}' as '{credentials.username}' was rejected by the "
                "ESA Euclid archive. If the password is wrong, a person should re-run "
                f"`agentic-astronomer login {self.name}` in a terminal."
            )

        self._credentials = credentials

    def _logout(self) -> None:
        self._credentials = None
        self.client.logout()

    # Cutouts

    def _candidates(
        self, table_name: str, id_column: str, coord: SkyCoord, filter_name: str, radius: float
    ) -> list[dict[str, Any]]:
        """Images in ``table_name`` whose outline contains ``coord``: nearest centre first,
        then the latest release and creation date."""
        icrs = coord.icrs
        ra, dec = float(icrs.ra.deg), float(icrs.dec.deg)
        adql = (
            f"SELECT TOP 20 {id_column} AS image_id, file_path, file_name, data_set_release, "
            "creation_date, stc_s, "
            f"DISTANCE(POINT('ICRS', ra, dec), POINT('ICRS', {ra!r}, {dec!r})) AS dist "
            f"FROM {table_name} WHERE filter_name = '{filter_name}' "
            f"AND 1 = CONTAINS(POINT('ICRS', ra, dec), CIRCLE('ICRS', {ra!r}, {dec!r}, {radius})) "
            "ORDER BY dist ASC, data_set_release DESC, creation_date DESC"
        )
        table, _, _ = self.run_adql(adql, 20)
        rows = [
            {k: (r[k].item() if hasattr(r[k], "item") else r[k]) for k in table.colnames}
            for r in table
        ]
        return [r for r in rows if polygon_contains(str(r["stc_s"]), icrs)]

    def _find_image(
        self, coord: SkyCoord, filter_name: str, *, allow_stacks: bool = True
    ) -> tuple[dict[str, Any], list[str]]:
        """The image to cut from: a MER mosaic tile containing ``coord`` if there is one,
        otherwise (if ``allow_stacks``) an observation stack (e.g. the M81 core has stacks
        but no MER tile)."""
        release = self.euclid_release
        tiles = self._candidates(release.mosaic_table, "tile_index", coord, filter_name, 0.5)
        if tiles:
            return {**tiles[0], "kind": "MER mosaic"}, []
        stacks = self._candidates(
            f"{release.schema}.observation_stack", "observation_id", coord, filter_name, 0.8
        )
        if stacks and not allow_stacks:
            raise ArchiveUnavailableError(
                f"No {release.label} MER mosaic covers this position; only observation stack "
                f"{stacks[0]['image_id']} does (not MER-processed: per-detector sky levels, "
                "often over-subtracted around large galaxies). Pass allow_stacks=True to use it."
            )
        if stacks:
            note = (
                f"No {release.label} MER mosaic covers this position, so the cutout is from "
                f"observation stack {stacks[0]['image_id']} (single-observation stack, not "
                "background-subtracted or MER-processed)."
            )
            return {**stacks[0], "kind": "observation stack"}, [note]
        icrs = coord.icrs
        raise ArchiveUnavailableError(
            f"No {release.label} {filter_name} image covers ({icrs.ra.deg:.5f}, "
            f"{icrs.dec.deg:+.5f}): neither a MER mosaic nor an observation stack. Try "
            "another band or check_coverage."
        )

    def cutout(
        self,
        coord: SkyCoord,
        size_arcsec: float,
        *,
        band: str | None = None,
        out_dir: Path | None = None,
        allow_stacks: bool = True,
    ) -> ImageResult:
        """Square-ish cutout of side ``size_arcsec`` from the MER mosaic covering ``coord``.

        Where no MER mosaic exists, an observation stack is used if ``allow_stacks`` (the
        result notes say so); its background is per detector quadrant, not MER-modelled."""
        band_key = normalise_band(band)
        if not 0 < size_arcsec <= self.max_cutout_arcsec:
            raise InvalidQueryError(
                f"size_arcsec must be > 0 and <= {self.max_cutout_arcsec:g}, got {size_arcsec:g}."
            )
        notes = list(self._require_coverage(coord))
        self.ensure_login()
        filter_name, instrument = BANDS[band_key]
        tile, image_notes = self._find_image(coord, filter_name, allow_stacks=allow_stacks)
        notes.extend(image_notes)
        server_file = f"{tile['file_path']}/{tile['file_name']}"
        params = {
            "ra_deg": float(coord.icrs.ra.deg),
            "dec_deg": float(coord.icrs.dec.deg),
            "size_arcsec": float(size_arcsec),
            "band": band_key,
        }
        dest = output_path(
            self.name, f"cutout_{band_key}", params, ".fits", coord=coord, out_dir=out_dir
        )
        # A fresh directory per call: astroquery returns every file in the output
        # directory when the download is compressed.
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            good: Path | None = None
            problems: list[str] = []
            for attempt in range(CUTOUT_ATTEMPTS):
                # Transient failures seen in Nov 2026: HTTP 500 "CTYPE1 not found" on NISP
                # stacks (astroquery then returns None), empty HTTP 200 bodies, and cutouts
                # of the wrong position under concurrent requests. Validate, then retry.
                if attempt:
                    time.sleep(CUTOUT_RETRY_WAIT_S)
                try:
                    with _CUTOUT_LOCK:
                        files = self.client.get_cutout(
                            file_path=server_file,
                            instrument=instrument,
                            id=str(tile["image_id"]),
                            coordinate=coord.icrs,
                            radius=(size_arcsec / 2) * u.arcsec,
                            output_file=str(Path(tmp) / f"cutout{attempt}.fits"),
                        )
                except Exception as exc:
                    raise ArchiveUnavailableError(
                        f"Euclid cutout service failed ({type(exc).__name__}: "
                        f"{short_message(exc)}). Try again later or check archive_status."
                    ) from exc
                fits_files = [Path(f) for f in (files or []) if re.search(r"\.fits?$", str(f))]
                if not fits_files:
                    problems.append("no file")
                    continue
                problem = _validate_cutout(fits_files[0], coord, size_arcsec)
                if problem is None:
                    good = fits_files[0]
                    break
                problems.append(problem)
            if good is None:
                raise ArchiveUnavailableError(
                    f"The Euclid cutout service did not return a usable cutout in "
                    f"{CUTOUT_ATTEMPTS} attempts ({'; '.join(problems)}). Try again later or "
                    "check archive_status."
                )
            if len(problems):
                notes.append(f"Retried after: {'; '.join(problems)}.")
            shutil.move(str(good), dest)
        return finish_image(
            self,
            dest,
            band=band_key,
            query={
                "cutout_service": "astroquery.esa.euclid.get_cutout",
                **params,
                "file_path": server_file,
                "image_kind": tile["kind"],
                "image_id": tile["image_id"],
            },
            service_url=TAP_URL,
            release=self.release,
            notes=notes,
            extra={"image": {k: v for k, v in tile.items() if k != "stc_s"}},
            expected=(coord, size_arcsec),
        )


@register
class EuclidDR1(EuclidArchive):
    name = "euclid-dr1"
    title = "Euclid DR1 (ESA)"
    description = (
        "Euclid Data Release 1 (DR1-Foundation, 2026): VIS and NISP Y/J/H imaging and the "
        "MER catalogue of the Wide Survey (~2,000 deg2) plus the Euclid Deep Fields. Cone "
        "search uses dr1.mer_catalogue_wide_survey; Deep-field catalogues "
        "(dr1.mer_catalogue_deep_*) are available through ADQL."
    )
    euclid_release = DR1

    @classmethod
    def _default_coverage(cls) -> Coverage:
        return MOCCoverage(
            "Euclid DR1: Wide Survey plus Deep and calibration fields (union of the MER tile "
            "and VIS observation-stack outlines)",
            url=f"{TAP_URL}#footprint={DR1.mosaic_table}+dr1.observation_stack:VIS:depth10",
            downloader=lambda _url: build_footprint_moc(
                (DR1.mosaic_table, "dr1.observation_stack")
            ),
        )


@register
class EuclidQ1(EuclidArchive):
    name = "euclid-q1"
    title = "Euclid Q1 (ESA)"
    description = (
        "Euclid Quick Release Q1 (2025): Euclid Deep Fields North, South, Fornax and "
        "LDN 1641, about 63 deg2. Cone search uses q1.mer_catalogue."
    )
    euclid_release = Q1

    @classmethod
    def _default_coverage(cls) -> Coverage:
        return MOCCoverage.from_mocserver(
            "CDS/P/Euclid/Q1/VIS",
            "Euclid Q1: Euclid Deep Fields North, South, Fornax and LDN 1641",
        )
