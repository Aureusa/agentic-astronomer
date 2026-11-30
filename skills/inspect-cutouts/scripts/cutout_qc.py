"""Mechanical quality checks for a folder of cutouts; writes qc.csv and suggests flags.

    python cutout_qc.py <folder> [--out <folder>/qc.csv]

Per cutout: shape, NaN fraction, fraction of pixels exactly 0 (Euclid MER mosaics set
saturated cores to 0), peak signal-to-noise, offset of the image centre from the requested
position (from the provenance sidecar), and whether the pixels duplicate another cutout.
Suggested flags:

  missing_data   > 1 % NaN pixels (edge of the footprint, gaps)
  saturated      > 0.1 % pixels exactly 0 inside the image (saturated star core)
  truncated      smaller than the batch's typical shape (cut at an image edge)
  wrong_position image centre > 1" (or 1.5 px) from the requested position
  duplicate      pixel-identical to another cutout
  no_source      peak < 5 sigma above the background (nothing detected)

Things only the eye sees (satellite trails, ghosts, blends, diffraction spikes reaching
in from outside, odd backgrounds) need a look at the mosaic: see SKILL.md.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import warnings
from collections import Counter
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.wcs import WCS


def measure(path: Path) -> dict[str, object]:
    with fits.open(path, memmap=True) as hdul:
        hdu = next(h for h in hdul if h.is_image and h.data is not None)
        data = np.asarray(hdu.data, dtype=np.float32)
        header = hdu.header
    finite = np.isfinite(data)
    values = data[finite]
    row: dict[str, object] = {
        "file": path.name,
        "id": path.stem,
        "shape": "x".join(str(n) for n in data.shape),
        "nan_fraction": round(1 - finite.mean(), 4),
        "zero_fraction": round(float(np.mean(values == 0)) if values.size else 0.0, 4),
        "hash": hashlib.md5(data.tobytes()).hexdigest(),
    }
    if values.size:
        median = float(np.median(values))
        mad = float(np.median(np.abs(values - median))) * 1.4826 or 1e-12
        row["peak_snr"] = round((float(values.max()) - median) / mad, 1)
    else:
        row["peak_snr"] = 0.0
    row["offset_arcsec"] = ""
    side = path.with_name(path.name + ".provenance.json")
    if side.exists():
        query = json.loads(side.read_text()).get("query", {})
        if isinstance(query, dict) and "ra_deg" in query:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                wcs = WCS(header).celestial
            ny, nx = data.shape[-2:]
            centre = wcs.pixel_to_world((nx - 1) / 2, (ny - 1) / 2)
            requested = SkyCoord(query["ra_deg"] * u.deg, query["dec_deg"] * u.deg)
            row["offset_arcsec"] = round(float(centre.separation(requested).arcsec), 2)
    return row


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("folder")
    parser.add_argument("--out")
    args = parser.parse_args()
    folder = Path(args.folder)
    files = sorted(p for p in folder.glob("*.fits"))
    if not files:
        print(f"No FITS files in {folder}")
        return 1
    rows = [measure(p) for p in files]
    typical = Counter(r["shape"] for r in rows).most_common(1)[0][0]
    hashes = Counter(r["hash"] for r in rows)
    for r in rows:
        flags = []
        if float(r["nan_fraction"]) > 0.01:
            flags.append("missing_data")
        if float(r["zero_fraction"]) > 0.001:
            flags.append("saturated")
        if r["shape"] != typical:
            flags.append("truncated")
        if r["offset_arcsec"] != "" and float(r["offset_arcsec"]) > 1.0:
            flags.append("wrong_position")
        if hashes[r["hash"]] > 1:
            flags.append("duplicate")
        if float(r["peak_snr"]) < 5:
            flags.append("no_source")
        r["suggested_flags"] = ";".join(flags)
    out = Path(args.out) if args.out else folder / "qc.csv"
    fields = [
        "id",
        "file",
        "shape",
        "nan_fraction",
        "zero_fraction",
        "peak_snr",
        "offset_arcsec",
        "suggested_flags",
    ]
    with open(out, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    counts = Counter(f for r in rows for f in str(r["suggested_flags"]).split(";") if f)
    flagged = sum(bool(r["suggested_flags"]) for r in rows)
    print(
        f"{len(rows)} cutouts (typical shape {typical}); {flagged} with suggested flags: "
        + (", ".join(f"{k} {v}" for k, v in counts.most_common()) or "none")
    )
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
