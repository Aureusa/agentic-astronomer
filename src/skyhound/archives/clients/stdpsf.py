"""STScI empirical PSF libraries for HST and JWST ("STDPSF" files, J. Anderson et al.).

Each file holds a grid of empirical PSFs across one detector for one filter: a FITS cube
(n_psf, 101, 101), 4x supersampled, with the grid's detector positions in the header
(``IPSFXnn`` / ``JPSFYnn``). Sampling every 4th point from the centre gives the PSF on
the native pixel grid (25 x 25 px), the fraction of a star's light per pixel.

Library (listed at run time, cached):

- HST: https://www.stsci.edu/~jayander/HST1PASS/LIB/PSFs/STDPSFs/<INSTRUMENT>/
  ACSWFC, ACSHRC, ACSSBC, WFC3UV, WFC3IR, WFPC2.
- JWST: https://www.stsci.edu/~jayander/JWST1PASS/LIB/PSFs/STDPSFs/
  NIRCam/SWC/<FILTER>/ (per detector NRCA1..B4), NIRCam/LWC/ (NRCAL, NRCBL), NIRISS/, MIRI/.

Plain HTTP; no archive, result or provenance types here.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import requests
from astropy.io import fits

HST_ROOT = "https://www.stsci.edu/~jayander/HST1PASS/LIB/PSFs/STDPSFs/"
JWST_ROOT = "https://www.stsci.edu/~jayander/JWST1PASS/LIB/PSFs/STDPSFs/"
SUPERSAMPLING = 4

PIXEL_SCALE_ARCSEC = {
    "ACSWFC": 0.05,
    "ACSHRC": 0.025,
    "ACSSBC": 0.032,
    "WFC3UV": 0.0396,
    "WFC3IR": 0.1283,
    "WFPC2": 0.0996,
    "NIRCAM_SW": 0.0311,
    "NIRCAM_LW": 0.0630,
    "NIRISS": 0.0656,
    "MIRI": 0.1108,
}
CITATION = {
    "HST": (
        "HST empirical PSFs from the STScI library of J. Anderson (Anderson & King 2000, PASP "
        "112, 1360; Anderson 2016, WFC3 ISR 2016-12)."
    ),
    "JWST": (
        "JWST empirical PSFs from the STScI library of J. Anderson (NIRCam, NIRISS: Libralato "
        "et al. 2023/2024; MIRI: Libralato et al. 2024)."
    ),
}
HST_INSTRUMENTS = ("ACSWFC", "WFC3UV", "WFC3IR", "ACSHRC", "ACSSBC", "WFPC2")
"""Preference order when only a filter is given."""


@dataclass(frozen=True)
class LibraryEntry:
    mission: str  # HST / JWST
    instrument: str  # ACSWFC, WFC3IR, NIRCAM, NIRISS, MIRI, ...
    detector: str | None  # NIRCam detector (NRCA1 ... NRCBL); None otherwise
    filter: str
    url: str
    variant: str = ""  # e.g. SM3 / SM4 (servicing-mission epochs), 1x1

    @property
    def pixel_scale_arcsec(self) -> float:
        if self.instrument == "NIRCAM":
            long = (self.detector or "").endswith("L")
            return PIXEL_SCALE_ARCSEC["NIRCAM_LW" if long else "NIRCAM_SW"]
        return PIXEL_SCALE_ARCSEC[self.instrument]


_HREF = re.compile(r'href="([^"?]+)"')
_NAME = re.compile(r"STDPSF_([A-Z0-9]+)_(F\d+[A-Z]+)(?:_([A-Za-z0-9]+))?\.fits$")
_lock = threading.Lock()
_entries: list[LibraryEntry] | None = None


def _links(session: requests.Session, url: str) -> list[str]:
    resp = session.get(url, timeout=60)
    resp.raise_for_status()
    return [h for h in _HREF.findall(resp.text) if not h.startswith("/")]


def _entries_in(
    session: requests.Session, mission: str, instrument: str, url: str
) -> list[LibraryEntry]:
    out = []
    for name in _links(session, url):
        m = _NAME.search(name)
        if not m:
            continue
        det, filt, variant = m.group(1), m.group(2), m.group(3) or ""
        detector = det if det.startswith("NRC") else None
        out.append(LibraryEntry(mission, instrument, detector, filt, url + name, variant))
    return out


def list_library(
    session: requests.Session | None = None, *, refresh: bool = False
) -> list[LibraryEntry]:
    """Every PSF file in the HST and JWST libraries (one listing per directory, cached)."""
    global _entries
    with _lock:
        if _entries is not None and not refresh:
            return _entries
        s = session or requests.Session()
        entries: list[LibraryEntry] = []
        for inst in HST_INSTRUMENTS:
            entries += _entries_in(s, "HST", inst, f"{HST_ROOT}{inst}/")
        entries += _entries_in(s, "JWST", "NIRISS", f"{JWST_ROOT}NIRISS/")
        entries += _entries_in(s, "JWST", "MIRI", f"{JWST_ROOT}MIRI/")
        entries += _entries_in(s, "JWST", "NIRCAM", f"{JWST_ROOT}NIRCam/LWC/")
        for sub in _links(s, f"{JWST_ROOT}NIRCam/SWC/"):
            if re.fullmatch(r"F\d+[A-Z]+/", sub):
                entries += _entries_in(s, "JWST", "NIRCAM", f"{JWST_ROOT}NIRCam/SWC/{sub}")
        _entries = entries
        return entries


def choose(
    entries: list[LibraryEntry],
    mission: str,
    filt: str,
    instrument: str | None = None,
    detector: str | None = None,
) -> LibraryEntry:
    """The library file for a mission/filter (instrument and detector optional)."""
    mission, filt = mission.upper(), filt.upper()
    pool = [e for e in entries if e.mission == mission and e.filter == filt]
    if instrument:
        pool = [e for e in pool if e.instrument == instrument.upper()]
    if detector:
        pool = [e for e in pool if (e.detector or "") == detector.upper()]
    if not pool:
        have = sorted({f"{e.instrument}:{e.filter}" for e in entries if e.mission == mission})
        raise LookupError(
            f"No {mission} library PSF for {instrument or ''}{':' if instrument else ''}{filt}"
            f"{' detector ' + detector if detector else ''}. Available: {', '.join(have)}"
        )

    def rank(e: LibraryEntry) -> tuple[int, int, str]:
        order = HST_INSTRUMENTS.index(e.instrument) if e.instrument in HST_INSTRUMENTS else 0
        # Prefer the plain file, then the latest epoch (SM4 > SM3); NIRCam module A, det 1/L.
        variant = {"": 0, "SM4": 1, "SM3": 2}.get(e.variant, 3)
        return order, variant, e.detector or ""

    return sorted(pool, key=rank)[0]


def download(entry: LibraryEntry, cache_dir: Path, session: requests.Session | None = None) -> Path:
    """The library file, downloaded once into ``cache_dir``."""
    dest = cache_dir / entry.url.rsplit("/", 1)[1]
    if not dest.exists():
        resp = (session or requests.Session()).get(entry.url, timeout=120)
        resp.raise_for_status()
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(resp.content)
        tmp.replace(dest)
    return dest


def native_psf(
    path: Path, detector_xy: tuple[float, float] | None = None
) -> tuple[np.ndarray, tuple[int, int], int]:
    """Native-pixel PSF from a library file, nearest grid point to ``detector_xy``
    (default: the detector centre). Returns (psf 25x25, grid position, grid index)."""
    with fits.open(path) as hdul:
        cube = np.asarray(hdul[0].data, dtype=np.float64)
        header = hdul[0].header
    if cube.ndim == 2:
        cube = cube[None]
    nx, ny = int(header.get("NXPSFS", 1)), int(header.get("NYPSFS", 1))
    xs = [int(header[f"IPSFX{i:02d}"]) for i in range(1, nx + 1)]
    ys = [int(header[f"JPSFY{j:02d}"]) for j in range(1, ny + 1)]
    grid = [(x, y) for y in ys for x in xs]  # cube order: x fastest
    if len(grid) != cube.shape[0]:
        grid = [(0, 0)] * cube.shape[0]
    if detector_xy is None:
        detector_xy = (float(np.mean(xs)), float(np.mean(ys)))
    order = np.argsort([(gx - detector_xy[0]) ** 2 + (gy - detector_xy[1]) ** 2 for gx, gy in grid])
    for k in order:
        native = cube[k][SUPERSAMPLING // 2 :: SUPERSAMPLING, SUPERSAMPLING // 2 :: SUPERSAMPLING]
        if np.isfinite(native).all() and native.sum() > 0:
            return native, grid[int(k)], int(k)
    raise ValueError(f"{path.name} contains no non-empty PSF")
