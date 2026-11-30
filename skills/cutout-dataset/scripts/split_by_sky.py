"""Split a set of sources into train / validation / test by sky region (no spatial leakage).

    python split_by_sky.py <manifest.csv or any table> [--fractions 0.7 0.15 0.15]
        [--cell-arcmin 10] [--seed 0] [--out split.csv] [--min-sep-arcsec 10]

Whole sky cells (``--cell-arcmin`` on a side, roughly equal area) go to one split, so
neighbours never end up in different splits. Rows of a batch manifest whose status is not
ok / exists are left out. Prints the counts per split and a leakage check: the smallest
separation between two objects in different splits (should exceed --min-sep-arcsec,
typically the cutout size).
"""

from __future__ import annotations

import argparse
import csv
import math
import random
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from astropy.table import Table

from agentic_astronomer.core.sources import read_sources

NAMES = ("train", "validation", "test")


def min_separation_arcsec(a: np.ndarray, b: np.ndarray, chunk: int = 2000) -> float:
    """Smallest angular distance (arcsec) between unit vectors in a and b (numpy only)."""
    if not len(a) or not len(b):
        return math.inf
    best = -1.0
    for start in range(0, len(a), chunk):
        best = max(best, float((a[start : start + chunk] @ b.T).max()))
    return math.degrees(math.acos(min(1.0, best))) * 3600


def cell_of(ra: float, dec: float, size_deg: float) -> str:
    band = math.floor((dec + 90.0) / size_deg)
    centre_dec = -90.0 + (band + 0.5) * size_deg
    width = size_deg / max(math.cos(math.radians(centre_dec)), 1e-3)
    return f"{band}_{math.floor((ra % 360.0) / width)}"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("table")
    parser.add_argument("--fractions", type=float, nargs=3, default=[0.7, 0.15, 0.15])
    parser.add_argument("--cell-arcmin", type=float, default=10.0)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out")
    parser.add_argument("--min-sep-arcsec", type=float, default=10.0)
    args = parser.parse_args()

    path = Path(args.table)
    keep: set[str] | None = None
    if path.name == "manifest.csv":
        with open(path) as fh:
            keep = {r["id"] for r in csv.DictReader(fh) if r["status"] in ("ok", "exists")}
    sources = read_sources(path, id_col="id" if keep is not None else None)
    table: Table = sources.table
    if keep is not None:
        table = table[[str(i) in keep for i in table["id"]]]
    if len(table) < 3:
        print("Need at least 3 sources.", file=sys.stderr)
        return 1

    size_deg = args.cell_arcmin / 60.0
    cells: dict[str, list[int]] = defaultdict(list)
    for i, (ra, dec) in enumerate(zip(table["ra_deg"], table["dec_deg"], strict=True)):
        cells[cell_of(float(ra), float(dec), size_deg)].append(i)

    order = list(cells)
    random.Random(args.seed).shuffle(order)
    total = len(table)
    targets = [f / sum(args.fractions) * total for f in args.fractions]
    counts = [0, 0, 0]
    assignment: dict[str, int] = {}
    for cell in order:  # give each cell to the split furthest below its target
        k = max(range(3), key=lambda j: targets[j] - counts[j])
        assignment[cell] = k
        counts[k] += len(cells[cell])

    split = np.empty(total, dtype=object)
    cell_ids = np.empty(total, dtype=object)
    for cell, rows in cells.items():
        for i in rows:
            split[i] = NAMES[assignment[cell]]
            cell_ids[i] = cell

    ra_all = np.radians(np.asarray(table["ra_deg"], float))
    dec_all = np.radians(np.asarray(table["dec_deg"], float))
    xyz = np.stack(
        [np.cos(dec_all) * np.cos(ra_all), np.cos(dec_all) * np.sin(ra_all), np.sin(dec_all)],
        axis=1,
    )
    closest = math.inf
    for a in range(3):
        for b in range(a + 1, 3):
            closest = min(
                closest, min_separation_arcsec(xyz[split == NAMES[a]], xyz[split == NAMES[b]])
            )

    out = Path(args.out) if args.out else path.with_name("split.csv")
    with open(out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "ra_deg", "dec_deg", "cell", "split"])
        for i in range(total):
            writer.writerow(
                [
                    table["id"][i],
                    f"{table['ra_deg'][i]:.7f}",
                    f"{table['dec_deg'][i]:.7f}",
                    cell_ids[i],
                    split[i],
                ]
            )

    print(
        f"{total} sources in {len(cells)} cells of {args.cell_arcmin:g}' -> "
        + ", ".join(f"{n}: {counts[k]} ({counts[k] / total:.0%})" for k, n in enumerate(NAMES))
    )
    ok = closest >= args.min_sep_arcsec
    print(
        f'Leakage check: closest pair in different splits is {closest:.1f}" apart '
        f'({"OK" if ok else "TOO CLOSE"}; required >= {args.min_sep_arcsec:g}")'
    )
    print(f"Wrote {out}")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
