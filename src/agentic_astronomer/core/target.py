"""Cutouts of one target from every archive/band that covers it (up to ``max_images``).

Candidates are tried in ``DEFAULT_CANDIDATES`` order (Euclid first, then HST, then the
all-sky surveys from optical to UV/IR). Each is skipped quietly if it does not cover the
target, so the result holds the best available views. Output::

    <out_dir>/targets/<target>_<size>arcsec/
        01_euclid-dr1_VIS.fits (+ .provenance.json)
        02_mast_HST.fits ...
        mosaic.png          labelled overview (for people)
        manifest.csv        archive, band, status, path, note
        CITATIONS.txt       acknowledgements for everything in the folder
        summary.json

Runs in-process (``run_target_cutouts``) or as a background job (``core.jobs``).
"""

from __future__ import annotations

import csv
import inspect
import json
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from agentic_astronomer.archives import get_archive
from agentic_astronomer.archives.base import Archive, Capability
from agentic_astronomer.core.citations import collect_citations
from agentic_astronomer.core.coords import parse_target
from agentic_astronomer.core.coverage import CoverageStatus
from agentic_astronomer.core.errors import (
    AgenticAstronomerError,
    InvalidQueryError,
    OutsideCoverageError,
    short_message,
)
from agentic_astronomer.core.output import output_dir
from agentic_astronomer.core.provenance import sidecar_path
from agentic_astronomer.core.sources import safe_filename

DEFAULT_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("euclid-dr1", "VIS"),
    ("euclid-dr1", "NIR_H"),
    ("euclid-q1", "VIS"),
    ("mast", "HST"),
    ("hips2fits", "PanSTARRS-r"),
    ("hips2fits", "DSS2-red"),
    ("hips2fits", "2MASS-K"),
    ("hips2fits", "WISE-W1"),
    ("hips2fits", "GALEX-NUV"),
    ("hips2fits", "DSS2-blue"),
    ("hips2fits", "PanSTARRS-g"),
    ("hips2fits", "2MASS-J"),
    ("hips2fits", "WISE-W3"),
    ("hips2fits", "GALEX-FUV"),
)
MAX_SIZE_ARCSEC = {"euclid-dr1": 600.0, "euclid-q1": 600.0, "mast": 60.0}
"""Per-archive size limits; larger requests are clamped (with a note) instead of failing."""
MAX_IMAGES = 20
STACK_LABEL = " (obs. stack, no MER)"
REGIME_ORDER = ("Optical", "Infrared", "UV", "X-ray", "Radio", "Gamma-ray", "Gas-lines", "None")


def discover_surveys(coord: Any, *, limit: int = 30, timeout: float = 60.0) -> list[str]:
    """HiPS image surveys with science (FITS) tiles covering ``coord``, picked for variety:
    round-robin over wavelength regimes, finest pixel scale first, one per survey family.

    Hundreds of surveys can cover a well-known object (475 for M81), so this ranks them;
    the caller's ``max_images`` decides how many are fetched.
    """
    import requests

    from agentic_astronomer.core.coverage import MOCSERVER_URL

    icrs = coord.icrs
    params: dict[str, str | float] = {
        "RA": float(icrs.ra.deg),
        "DEC": float(icrs.dec.deg),
        "SR": 0.001,
        "dataproduct_type": "image",
        "fmt": "json",
        "fields": "ID,hips_tile_format,hips_pixel_scale,obs_regime",
    }
    try:
        response = requests.get(MOCSERVER_URL, params=params, timeout=timeout)
        response.raise_for_status()
        records = response.json()
    except Exception:
        return []

    def scale(record: dict[str, Any]) -> float:
        try:
            return float(record.get("hips_pixel_scale") or "inf")
        except ValueError:
            return float("inf")

    by_regime: dict[str, list[dict[str, Any]]] = {}
    for record in sorted(records, key=scale):
        if "fits" not in str(record.get("hips_tile_format", "")).lower():
            continue
        regime = str(record.get("obs_regime") or "None")
        by_regime.setdefault(regime, []).append(record)
    order = [r for r in REGIME_ORDER if r in by_regime] + sorted(set(by_regime) - set(REGIME_ORDER))
    picked: list[str] = []
    families: set[str] = set()
    while len(picked) < limit and any(by_regime[r] for r in order):
        for regime in order:
            while by_regime[regime]:
                record = by_regime[regime].pop(0)
                family = str(record["ID"]).rsplit("/", 1)[0]
                if family not in families:
                    families.add(family)
                    picked.append(str(record["ID"]))
                    break
            if len(picked) >= limit:
                break
    return picked


@dataclass
class TargetSpec:
    target: str
    size_arcsec: float = 300.0
    max_images: int = 10
    candidates: list[list[str]] | None = None
    """[[archive, band], ...] to try instead of the defaults (in order)."""
    allow_stacks: bool = False
    """Euclid: also use un-mosaicked observation stacks where no MER mosaic exists (their
    sky levels are per detector quadrant and often look patchy around large galaxies)."""
    discover: bool = False
    """After Euclid and HST, use HiPS surveys found for this position (varied wavelengths)
    instead of the fixed list of all-sky surveys."""
    out_dir: str | None = None
    name: str | None = None

    def folder(self) -> Path:
        name = self.name or f"{safe_filename(self.target)}_{self.size_arcsec:g}arcsec"
        return output_dir(self.out_dir) / "targets" / safe_filename(name)


@dataclass
class TargetSummary:
    target: dict[str, Any]
    folder: Path
    images: list[dict[str, Any]]
    mosaic: list[str]
    elapsed_s: float
    skipped: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        out = asdict(self)
        out["folder"] = str(self.folder)
        out["elapsed_s"] = round(self.elapsed_s, 1)
        out["skipped"] = self.skipped[:20]
        return out


def _covers(archive: Archive, band: str, coord: Any, radius: float) -> tuple[bool, str]:
    """Quick coverage test, including the survey-level footprint for hips2fits."""
    check = archive.check_coverage(coord, radius)
    if check.status is CoverageStatus.OUTSIDE:
        return False, "outside the footprint"
    survey_coverage = getattr(archive, "survey_coverage", None)
    if callable(survey_coverage):
        from agentic_astronomer.archives.hips2fits import resolve_survey

        survey = survey_coverage(resolve_survey(band)).check(coord, radius)
        if survey.status is CoverageStatus.OUTSIDE:
            return False, "outside the survey footprint"
    return True, ""


def run_target_cutouts(spec: TargetSpec) -> TargetSummary:
    """Make up to ``max_images`` cutouts of one target (see module docstring)."""
    start = time.monotonic()
    if not 0 < spec.max_images <= MAX_IMAGES:
        raise InvalidQueryError(f"max_images must be between 1 and {MAX_IMAGES}.")
    if spec.size_arcsec <= 0:
        raise InvalidQueryError("size_arcsec must be > 0.")
    parsed = parse_target(spec.target)
    coord = parsed.coord
    candidates: list[tuple[str, str]]
    if spec.candidates:
        candidates = [(str(c[0]), str(c[1])) for c in spec.candidates]
    elif spec.discover:
        found = discover_surveys(coord)
        fixed = [c for c in DEFAULT_CANDIDATES if c[0] != "hips2fits"]
        candidates = fixed + [("hips2fits", hips_id) for hips_id in found]
        if not found:
            candidates = list(DEFAULT_CANDIDATES)
    else:
        candidates = list(DEFAULT_CANDIDATES)
    folder = spec.folder()
    folder.mkdir(parents=True, exist_ok=True)

    images: list[dict[str, Any]] = []
    skipped: list[str] = []
    for archive_name, band in candidates:
        if len(images) >= spec.max_images:
            break
        label = f"{archive_name} {band}"
        try:
            archive = get_archive(archive_name)
            if not archive.supports(Capability.CUTOUT):
                skipped.append(f"{label}: no cutouts")
                continue
            size = min(spec.size_arcsec, MAX_SIZE_ARCSEC.get(archive_name, spec.size_arcsec))
            ok, why = _covers(archive, band, coord, size / 2)
            if not ok:
                skipped.append(f"{label}: {why}")
                continue
            with tempfile.TemporaryDirectory(dir=folder, prefix=".work-") as tmp:
                extra: dict[str, Any] = {}
                if "allow_stacks" in inspect.signature(archive.cutout).parameters:
                    extra["allow_stacks"] = spec.allow_stacks
                result = archive.cutout(coord, size, band=band, out_dir=Path(tmp), **extra)
                index = len(images) + 1
                dest = folder / f"{index:02d}_{archive_name}_{safe_filename(band)}.fits"
                shutil.move(str(result.path), dest)
                if result.provenance_path and result.provenance_path.exists():
                    shutil.move(str(result.provenance_path), sidecar_path(dest))
        except OutsideCoverageError as exc:
            skipped.append(f"{label}: {short_message(exc, 160)}")
            continue
        except AgenticAstronomerError as exc:
            skipped.append(f"{label}: {type(exc).__name__}: {short_message(exc, 160)}")
            continue
        except Exception as exc:
            skipped.append(f"{label}: unexpected {type(exc).__name__}: {short_message(exc, 160)}")
            continue
        notes = list(result.notes)
        if size < spec.size_arcsec:
            notes.insert(0, f"Size clamped to {size:g} arcsec (archive limit).")
        images.append(
            {
                "label": f"{archive_name} {result.band or band}"
                + (STACK_LABEL if any("observation stack" in n for n in result.notes) else ""),
                "archive": archive_name,
                "band": result.band or band,
                "path": str(dest),
                "size_arcsec": size,
                "shape": list(result.shape),
                "pixel_scale_arcsec": result.pixel_scale_arcsec,
                "notes": notes,
            }
        )

    mosaic: list[str] = []
    if images:
        from agentic_astronomer.core.quicklook import render_mosaic

        rendered = render_mosaic(
            [i["path"] for i in images],
            folder / "mosaic.png",
            labels=[i["label"] for i in images],
            tile_px=256,
            ncols=min(5, len(images)),
        )
        mosaic = rendered["pages"]
        cites = collect_citations([folder])
        (folder / "CITATIONS.txt").write_text(cites["acknowledgement"] + "\n")

    with open(folder / "manifest.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=["label", "archive", "band", "path", "notes"])
        writer.writeheader()
        for image in images:
            writer.writerow(
                {k: image[k] if k != "notes" else " | ".join(image[k]) for k in writer.fieldnames}
            )
    summary = TargetSummary(
        parsed.summary(), folder, images, mosaic, time.monotonic() - start, skipped
    )
    (folder / "summary.json").write_text(json.dumps(summary.summary(), indent=2, default=str))
    if not images:
        raise OutsideCoverageError(
            f"No archive returned an image of {spec.target!r}. Tried: {'; '.join(skipped[:10])}"
        )
    return summary
