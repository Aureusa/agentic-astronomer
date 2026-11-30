"""Cutouts for every source in a list: resumable, parallel, with a manifest.

Run it directly (``run_batch_cutouts``), from the CLI (``agentic-astronomer
batch-cutouts``) or as a background job (``core.jobs``). Output layout::

    <out_dir>/batches/<batch name>/
        <source id>.fits                    one cutout per source
        <source id>.fits.provenance.json
        manifest.csv                        id, ra_deg, dec_deg, status, path, error
        CITATION.txt                        what to cite for this data

Statuses: ``ok`` (downloaded now), ``exists`` (already there: resumed), ``outside``
(position not covered; no request made), ``failed`` (error message in ``error``).
"""

from __future__ import annotations

import csv
import shutil
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.archives import get_archive
from agentic_astronomer.archives.base import Archive, Capability
from agentic_astronomer.core.cache import cache_key
from agentic_astronomer.core.coverage import CoverageStatus
from agentic_astronomer.core.errors import (
    AgenticAstronomerError,
    CapabilityNotSupportedError,
    InvalidQueryError,
    OutsideCoverageError,
    short_message,
)
from agentic_astronomer.core.output import output_dir
from agentic_astronomer.core.provenance import sidecar_path
from agentic_astronomer.core.sources import SourceList, read_sources, safe_filename

DEFAULT_MAX_OBJECTS = 5000
MAX_WORKERS = 8
MANIFEST_FIELDS = ("id", "ra_deg", "dec_deg", "status", "path", "error")

Progress = Callable[[dict[str, Any]], None]


@dataclass
class BatchSpec:
    """Everything needed to (re)run a batch; JSON-serialisable."""

    sources: str
    archive: str
    size_arcsec: float
    band: str | None = None
    out_dir: str | None = None
    name: str | None = None
    ra_col: str | None = None
    dec_col: str | None = None
    id_col: str | None = None
    name_col: str | None = None
    max_objects: int = DEFAULT_MAX_OBJECTS
    workers: int = 4
    overwrite: bool = False

    def batch_name(self) -> str:
        if self.name:
            return safe_filename(self.name)
        key = cache_key(
            "batch",
            {
                "sources": self.sources,
                "archive": self.archive,
                "band": self.band,
                "size": self.size_arcsec,
            },
        )[:8]
        band = safe_filename(self.band or "default").replace("/", "_")
        return f"{self.archive}_{band}_{self.size_arcsec:g}arcsec_{key}"

    def batch_dir(self) -> Path:
        return output_dir(self.out_dir) / "batches" / self.batch_name()


@dataclass
class BatchSummary:
    batch_dir: Path
    manifest: Path
    n_sources: int
    counts: dict[str, int]
    elapsed_s: float
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        out = asdict(self)
        out["batch_dir"] = str(self.batch_dir)
        out["manifest"] = str(self.manifest)
        out["elapsed_s"] = round(self.elapsed_s, 1)
        out["failures"] = self.failures[:10]
        if not out["notes"]:
            del out["notes"]
        return out


def _write_manifest(path: Path, rows: list[dict[str, Any]]) -> None:
    tmp = path.with_suffix(".csv.tmp")
    with open(tmp, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


def _unique_ids(sources: SourceList) -> list[str]:
    seen: Counter[str] = Counter()
    out = []
    for raw in sources.table["id"]:
        base = safe_filename(str(raw))
        seen[base] += 1
        out.append(base if seen[base] == 1 else f"{base}_{seen[base]}")
    return out


def run_batch_cutouts(
    spec: BatchSpec,
    *,
    archive: Archive | None = None,
    sources: SourceList | None = None,
    progress: Progress | None = None,
) -> BatchSummary:
    """Make one cutout per source. Safe to re-run: existing files are kept."""
    start = time.monotonic()
    archive = archive or get_archive(spec.archive)
    if not archive.supports(Capability.CUTOUT):
        raise CapabilityNotSupportedError(
            f"Archive '{archive.name}' has no cutouts; use list_archives to find one."
        )
    sources = sources or read_sources(
        spec.sources,
        ra_col=spec.ra_col,
        dec_col=spec.dec_col,
        id_col=spec.id_col,
        name_col=spec.name_col,
    )
    if len(sources) == 0:
        raise InvalidQueryError(f"No usable sources in {spec.sources!r}.")
    if len(sources) > spec.max_objects:
        raise InvalidQueryError(
            f"{len(sources)} sources is more than max_objects={spec.max_objects}. Raise "
            "max_objects if this is intended (large batches put real load on the archive)."
        )
    workers = max(1, min(int(spec.workers), MAX_WORKERS))
    batch_dir = spec.batch_dir()
    batch_dir.mkdir(parents=True, exist_ok=True)
    manifest = batch_dir / "manifest.csv"
    (batch_dir / "CITATION.txt").write_text(archive.citation() + "\n")

    ids = _unique_ids(sources)
    rows: list[dict[str, Any]] = []
    todo: list[int] = []
    radius = spec.size_arcsec / 2
    for i, (ident, ra, dec) in enumerate(
        zip(ids, sources.table["ra_deg"], sources.table["dec_deg"], strict=True)
    ):
        target = batch_dir / f"{ident}.fits"
        row = {
            "id": ident,
            "ra_deg": float(ra),
            "dec_deg": float(dec),
            "status": "",
            "path": str(target),
            "error": "",
        }
        if target.exists() and not spec.overwrite:
            row["status"] = "exists"
        else:
            # Coverage first, in this thread (loads the coverage map once, no requests).
            check = archive.check_coverage(SkyCoord(ra * u.deg, dec * u.deg), radius)
            if check.status is CoverageStatus.OUTSIDE:
                row.update(status="outside", path="", error="outside the archive's footprint")
            else:
                todo.append(i)
        rows.append(row)

    lock = threading.Lock()
    done = len(rows) - len(todo)

    def report() -> None:
        if progress is not None:
            counts = Counter(r["status"] for r in rows if r["status"])
            progress(
                {
                    "done": done,
                    "total": len(rows),
                    "counts": dict(counts),
                    "elapsed_s": round(time.monotonic() - start, 1),
                }
            )

    def one(i: int) -> None:
        row = rows[i]
        coord = SkyCoord(row["ra_deg"] * u.deg, row["dec_deg"] * u.deg)
        target = Path(row["path"])
        with tempfile.TemporaryDirectory(dir=batch_dir, prefix=".work-") as tmp:
            try:
                result = archive.cutout(coord, spec.size_arcsec, band=spec.band, out_dir=Path(tmp))
                shutil.move(str(result.path), target)
                if result.provenance_path and result.provenance_path.exists():
                    shutil.move(str(result.provenance_path), sidecar_path(target))
                row["status"] = "ok"
            except OutsideCoverageError as exc:
                row.update(status="outside", path="", error=short_message(exc, 300))
            except AgenticAstronomerError as exc:
                row.update(status="failed", path="", error=short_message(exc, 300))
            except Exception as exc:
                row.update(
                    status="failed",
                    path="",
                    error=f"{type(exc).__name__}: {short_message(exc, 300)}",
                )

    report()
    last_write = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, i) for i in todo]
        for future in as_completed(futures):
            future.result()
            with lock:
                done += 1
                if time.monotonic() - last_write > 10 or done == len(rows):
                    _write_manifest(manifest, rows)
                    last_write = time.monotonic()
                report()
    _write_manifest(manifest, rows)

    counts = dict(Counter(r["status"] for r in rows))
    failures = [f"{r['id']}: {r['error']}" for r in rows if r["status"] == "failed"]
    notes = []
    if sources.skipped:
        notes.append(
            f"{len(sources.skipped)} rows of the source list were skipped "
            f"(e.g. {sources.skipped[0][1]})."
        )
    if counts.get("failed"):
        notes.append("Re-run the same batch to retry failed sources; finished ones are kept.")
    return BatchSummary(
        batch_dir, manifest, len(rows), counts, time.monotonic() - start, failures, notes
    )
