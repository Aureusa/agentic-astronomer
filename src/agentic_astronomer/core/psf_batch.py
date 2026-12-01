"""Many PSFs in one job: positions x (archive, band) pairs.

Typical uses: the PSF of one survey band at many positions (PSF variation over a field,
or one PSF per simulated object), or the PSFs of several surveys / bands at one position
(to make matched mock images). Each PSF is a separate FITS file (see ``core.psf``); the
job also writes ``manifest.csv`` (one row per PSF: status, kind, FWHM, path) and, per
(archive, band), a cube ``cube_<archive>_<band>.fits`` (one plane per position, same
size and pixel scale) with a table of the positions. Re-running skips finished PSFs.
"""

from __future__ import annotations

import csv
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits
from astropy.table import Table

from agentic_astronomer.archives import get_archive
from agentic_astronomer.core.cache import cache_key
from agentic_astronomer.core.coords import parse_target
from agentic_astronomer.core.errors import AgenticAstronomerError, InvalidQueryError, short_message
from agentic_astronomer.core.output import output_dir
from agentic_astronomer.core.sources import read_sources, safe_filename

MAX_PSFS = 2000
MANIFEST_FIELDS = (
    "id",
    "ra_deg",
    "dec_deg",
    "archive",
    "band",
    "method",
    "status",
    "kind",
    "fwhm_arcsec",
    "pixel_scale_arcsec",
    "path",
    "error",
)

Progress = Callable[[dict[str, Any]], None]


def parse_survey(spec: str) -> tuple[str, str | None]:
    """'euclid-dr1:VIS' -> ('euclid-dr1', 'VIS'); 'mast:JWST:F200W' -> ('mast', 'JWST:F200W')."""
    archive, _, band = spec.strip().partition(":")
    if not archive:
        raise InvalidQueryError(f"Bad survey spec {spec!r}; use '<archive>:<band>'.")
    return archive, band or None


@dataclass
class PSFBatchSpec:
    """JSON-serialisable description of a PSF batch."""

    surveys: list[str]
    sources: str | None = None
    target: str | None = None
    method: str = "auto"
    size_px: int | None = None
    name: str | None = None
    out_dir: str | None = None
    ra_col: str | None = None
    dec_col: str | None = None
    id_col: str | None = None

    def __post_init__(self) -> None:
        if not self.surveys:
            raise InvalidQueryError("Give at least one survey as '<archive>:<band>'.")
        if (self.sources is None) == (self.target is None):
            raise InvalidQueryError("Give either sources (a file/URL) or one target.")
        for s in self.surveys:
            parse_survey(s)

    def folder(self) -> Path:
        if self.name:
            name = safe_filename(self.name)
        else:
            key = cache_key("psf-batch", {k: v for k, v in asdict(self).items() if k != "out_dir"})
            name = f"psfs_{key[:8]}"
        return output_dir(self.out_dir) / "psfs" / name


@dataclass
class PSFBatchSummary:
    folder: Path
    manifest: Path
    counts: dict[str, int]
    cubes: list[str]
    elapsed_s: float
    failures: list[str] = field(default_factory=list)
    mosaic: str | None = None

    def summary(self) -> dict[str, Any]:
        out = asdict(self)
        out["folder"], out["manifest"] = str(self.folder), str(self.manifest)
        out["elapsed_s"] = round(self.elapsed_s, 1)
        out["failures"] = self.failures[:10]
        return out


def _positions(spec: PSFBatchSpec) -> list[tuple[str, float, float]]:
    if spec.target is not None:
        coord = parse_target(spec.target).coord.icrs
        return [(safe_filename(spec.target), float(coord.ra.deg), float(coord.dec.deg))]
    assert spec.sources is not None
    src = read_sources(spec.sources, ra_col=spec.ra_col, dec_col=spec.dec_col, id_col=spec.id_col)
    return [(str(r["id"]), float(r["ra_deg"]), float(r["dec_deg"])) for r in src.table]


def run_psf_batch(spec: PSFBatchSpec, *, progress: Progress | None = None) -> PSFBatchSummary:
    from astropy.coordinates import SkyCoord

    start = time.time()
    folder = spec.folder()
    folder.mkdir(parents=True, exist_ok=True)
    positions = _positions(spec)
    jobs = [(p, s) for s in spec.surveys for p in positions]
    if len(jobs) > MAX_PSFS:
        raise InvalidQueryError(f"{len(jobs)} PSFs requested; the limit per job is {MAX_PSFS}.")
    manifest = folder / "manifest.csv"
    done: dict[tuple[str, str], dict[str, str]] = {}
    if manifest.exists():
        with open(manifest, newline="") as fh:
            for old in csv.DictReader(fh):
                if old["status"] == "ok" and Path(old["path"]).exists():
                    done[(old["id"], f"{old['archive']}:{old['band']}")] = old
    rows: list[dict[str, Any]] = []
    for n, ((pid, ra, dec), survey) in enumerate(jobs, start=1):
        archive_name, band = parse_survey(survey)
        key = (pid, f"{archive_name}:{band or ''}")
        if key in done:
            rows.append(done[key])
            continue
        row: dict[str, Any] = {
            "id": pid,
            "ra_deg": ra,
            "dec_deg": dec,
            "archive": archive_name,
            "band": band or "",
            "method": spec.method,
        }
        sub = folder / safe_filename(f"{archive_name}_{band or 'default'}".replace(":", "-"))
        try:
            result = get_archive(archive_name).psf(
                SkyCoord(ra, dec, unit="deg"),
                band=band,
                size_px=spec.size_px,
                method=spec.method,
                out_dir=sub,
            )
            target = sub / f"{safe_filename(pid)}.fits"
            Path(result.path).replace(target)
            if result.provenance_path:
                Path(result.provenance_path).replace(
                    target.with_name(target.name + ".provenance.json")
                )
            row.update(
                status="ok",
                kind=result.kind,
                fwhm_arcsec=result.fwhm_arcsec,
                pixel_scale_arcsec=result.pixel_scale_arcsec,
                path=str(target),
            )
        except AgenticAstronomerError as exc:
            row.update(status="failed", error=f"{type(exc).__name__}: {short_message(exc, 300)}")
        except Exception as exc:  # keep going; report it
            row.update(status="failed", error=f"{type(exc).__name__}: {short_message(exc, 300)}")
        rows.append(row)
        if progress:
            progress({"done": n, "total": len(jobs)})
    with open(manifest, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    cubes = _write_cubes(folder, rows)
    mosaic = _mosaic(folder, rows)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    failures = [
        f"{r['id']} {r['archive']}:{r['band']}: {r.get('error', '')}"
        for r in rows
        if r["status"] != "ok"
    ]
    return PSFBatchSummary(folder, manifest, counts, cubes, time.time() - start, failures, mosaic)


def _write_cubes(folder: Path, rows: list[dict[str, Any]]) -> list[str]:
    """One cube per (archive, band) whose PSFs share a shape and pixel scale."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        if r["status"] == "ok":
            groups.setdefault((r["archive"], r["band"]), []).append(r)
    out = []
    for (archive, band), members in groups.items():
        images = [fits.getdata(m["path"]).astype(np.float32) for m in members]
        if len({im.shape for im in images}) != 1:
            continue
        name = safe_filename(f"cube_{archive}_{band or 'default'}".replace(":", "-")) + ".fits"
        header = fits.Header()
        header["PIXSCALE"] = (float(members[0]["pixel_scale_arcsec"]), "arcsec per pixel")
        header["ARCHIVE"], header["BAND"] = archive, band
        header["COMMENT"] = "One PSF per plane (sum 1); positions in the POSITIONS table."
        table = Table(
            {
                "plane": np.arange(len(members)),
                "id": [m["id"] for m in members],
                "ra_deg": [float(m["ra_deg"]) for m in members],
                "dec_deg": [float(m["dec_deg"]) for m in members],
                "fwhm_arcsec": [float(m["fwhm_arcsec"] or np.nan) for m in members],
            }
        )
        hdus = fits.HDUList(
            [
                fits.PrimaryHDU(np.stack(images), header=header),
                fits.BinTableHDU(table, name="POSITIONS"),
            ]
        )
        hdus.writeto(folder / name, overwrite=True)
        out.append(str(folder / name))
    return out


def _mosaic(folder: Path, rows: list[dict[str, Any]]) -> str | None:
    paths = [Path(r["path"]) for r in rows if r["status"] == "ok"]
    if len(paths) < 2:
        return None
    from agentic_astronomer.core.quicklook import render_mosaic

    result = render_mosaic(paths, folder / "mosaic.png", method="log")
    pages = result.get("pages") or []
    return str(pages[0]) if pages else None
