"""Find positions for empty (blank-sky) cutouts: no catalogued source brighter than a limit.

    python find_empty_positions.py --archive euclid-dr1 --centre "61.24 -48.42" \
        [--field-arcmin 15] [--size 10] [--n 10] [--mag-limit 25] [--out empty_positions.csv]

Procedure:
1. Get the catalogue in the field: Euclid MER (VIS mag < limit, non-spurious) for
   euclid-dr1 / euclid-q1, Gaia DR3 (G < limit) for anything else.
2. Report the source density n and the typical separation l = 1/sqrt(n).
3. Lay a grid (step = size/4) over the field, minus a margin of one cutout size; keep points
   inside the archive's footprint whose nearest catalogued source is farther than the
   cutout's half-diagonal (size/sqrt(2)) + 1".
4. Rank by distance to the nearest source and pick the best --n, at least 2 cutout sizes
   apart from each other.
5. Verify: recount catalogue sources inside each chosen cutout (must be 0), and write the CSV
   (id, ra_deg, dec_deg, nearest_source_arcsec). Then run start_batch_cutouts on it.

"Empty" only means "nothing catalogued brighter than the limit"; fainter sources and
diffuse light can still be there. Say so when reporting.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from agentic_astronomer.archives import get_archive
from agentic_astronomer.core.coords import parse_target

MER_TABLES = {"euclid-dr1": "dr1.mer_catalogue_wide_survey", "euclid-q1": "q1.mer_catalogue"}
MAX_ROWS = 200_000


def catalogue(archive_name: str, ra: float, dec: float, radius_deg: float, mag_limit: float):
    """(ra, dec) arrays of catalogued sources brighter than mag_limit, and a label."""
    circle = f"CIRCLE('ICRS', {ra:.7f}, {dec:.7f}, {radius_deg:.7f})"
    if archive_name in MER_TABLES:
        flux_min = 10 ** ((23.9 - mag_limit) / 2.5)  # microJy
        adql = (
            f"SELECT right_ascension, declination FROM {MER_TABLES[archive_name]} "
            f"WHERE 1 = CONTAINS(POINT('ICRS', right_ascension, declination), {circle}) "
            f"AND spurious_flag = 0 AND flux_vis_psf BETWEEN {flux_min:.6f} AND 1000000000"
        )
        result = get_archive(archive_name).query(adql, max_rows=MAX_ROWS)
        cols, label = ("right_ascension", "declination"), f"Euclid MER VIS < {mag_limit:g}"
    else:
        adql = (
            f"SELECT ra, dec FROM gaiadr3.gaia_source WHERE 1 = CONTAINS("
            f"POINT('ICRS', ra, dec), {circle}) AND phot_g_mean_mag < {mag_limit:g}"
        )
        result = get_archive("gaia").query(adql, max_rows=MAX_ROWS)
        cols, label = ("ra", "dec"), f"Gaia DR3 G < {mag_limit:g}"
    if result.truncated:
        print(
            f"Warning: catalogue truncated at {MAX_ROWS} rows; use a smaller field.",
            file=sys.stderr,
        )
    table = Table.read(result.path)
    return np.asarray(table[cols[0]], float), np.asarray(table[cols[1]], float), label


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--archive", default="euclid-dr1")
    parser.add_argument("--centre", required=True, help="'ra dec' in degrees or a name")
    parser.add_argument("--field-arcmin", type=float, default=15.0, help="field diameter")
    parser.add_argument("--size", type=float, default=10.0, help="cutout size (arcsec)")
    parser.add_argument("--n", type=int, default=10)
    parser.add_argument("--mag-limit", type=float, default=25.0)
    parser.add_argument("--out", default="empty_positions.csv")
    args = parser.parse_args()

    centre = parse_target(args.centre).coord
    ra0, dec0 = float(centre.ra.deg), float(centre.dec.deg)
    radius = args.field_arcmin / 2 / 60.0
    src_ra, src_dec, label = catalogue(args.archive, ra0, dec0, radius, args.mag_limit)
    area_arcsec2 = math.pi * (radius * 3600) ** 2
    density = len(src_ra) / area_arcsec2
    typical = 1 / math.sqrt(density) if density else math.inf
    print(
        f"{len(src_ra)} sources ({label}) in a {args.field_arcmin:g}' field: "
        f'{density * 3600:.2f} per arcmin^2, typical separation {typical:.1f}"'
    )

    # Tangent-plane offsets in arcsec around the centre.
    cosd = math.cos(math.radians(dec0))
    sx, sy = (src_ra - ra0) * cosd * 3600, (src_dec - dec0) * 3600
    half = (radius * 3600) - args.size
    step = args.size / 4
    gx, gy = np.meshgrid(np.arange(-half, half + step, step), np.arange(-half, half + step, step))
    inside = gx**2 + gy**2 <= half**2
    gx, gy = gx[inside], gy[inside]
    nearest = np.full(gx.shape, np.inf)
    for start in range(0, len(gx), 500):
        dx = gx[start : start + 500, None] - sx[None, :]
        dy = gy[start : start + 500, None] - sy[None, :]
        if len(sx):
            nearest[start : start + 500] = np.sqrt(dx**2 + dy**2).min(axis=1)
    need = args.size / math.sqrt(2) + 1.0
    candidates = np.flatnonzero(nearest > need)
    archive = get_archive(args.archive)
    picked: list[int] = []
    for i in candidates[np.argsort(-nearest[candidates])]:
        if len(picked) == args.n:
            break
        if any(math.hypot(gx[i] - gx[j], gy[i] - gy[j]) < 2 * args.size for j in picked):
            continue
        coord = SkyCoord((ra0 + gx[i] / 3600 / cosd) * u.deg, (dec0 + gy[i] / 3600) * u.deg)
        if archive.check_coverage(coord, args.size).covered is False:
            continue
        picked.append(int(i))

    rows = []
    for k, i in enumerate(picked, start=1):
        ra, dec = ra0 + gx[i] / 3600 / cosd, dec0 + gy[i] / 3600
        inside_count = int(
            np.sum((np.abs(sx - gx[i]) <= args.size / 2) & (np.abs(sy - gy[i]) <= args.size / 2))
        )
        rows.append(
            [f"empty_{k:02d}", f"{ra:.7f}", f"{dec:.7f}", f"{nearest[i]:.1f}", inside_count]
        )
    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "ra_deg", "dec_deg", "nearest_source_arcsec", "sources_inside"])
        writer.writerows(rows)

    print(
        f'{len(candidates)} grid points have no source within {need:.1f}"; picked '
        f'{len(rows)} (>= {2 * args.size:g}" apart). Verification: '
        f"{sum(r[4] == 0 for r in rows)}/{len(rows)} contain no catalogued source."
    )
    if len(rows) < args.n:
        print(
            f"Only {len(rows)} of {args.n} found: use a larger field, a smaller cutout or "
            "a brighter magnitude limit.",
            file=sys.stderr,
        )
    print(f"Wrote {args.out}")
    return 0 if len(rows) == args.n else 2


if __name__ == "__main__":
    raise SystemExit(main())
