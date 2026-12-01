"""Find positions for empty (blank-sky) cutouts: no catalogued source brighter than a limit.

    python find_empty_positions.py --archive euclid-dr1 --centre "61.24 -48.42" \
        [--field-arcmin 15] [--size 10] [--n 10] [--mag-limit 25] [--out empty_positions.csv]
        [--registry <project>/blank_registry.csv]

Procedure:
1. Get the catalogue in the field: Euclid MER (VIS segmentation magnitude < limit,
   non-spurious, with each source's isophotal area) for euclid-dr1 / euclid-q1, Gaia DR3
   (G < limit) for anything else. The MER cut uses flux_segmentation, not flux_vis_psf:
   the PSF flux is NaN for many large galaxies and saturated stars (~15 % of sources
   larger than 300 px near EDF-S) and far too low for extended ones, so a PSF cut would
   drop exactly the sources that spoil a blank field.
2. Report the source density n and the typical separation l = 1/sqrt(n).
3. Lay a grid (step = size/4) over the field, minus a margin of one cutout size; keep points
   inside the archive's footprint where every catalogued source is farther than the
   cutout's half-diagonal (size/sqrt(2)) + 1" + the source's own extent (2 x its isophotal
   radius, sqrt(area/pi) x 0.1"/px, for MER; for Gaia a rough halo radius that grows with
   brightness, 30" x 10**(-0.2 (G - 10)), capped at 300": 30" at G = 10, 3" at G = 15),
   so big galaxies and star halos stay out.

Which catalogue: Euclid MER for euclid-dr1 / euclid-q1; Gaia DR3 for every other archive
(gaia, hips2fits, mast, ...). Gaia itself has no images: for "empty cutouts from Gaia"
find the positions with --archive gaia (or the imaging archive), then make the cutouts
with an imaging archive (hips2fits PanSTARRS / DSS2 / 2MASS ..., mast, euclid-dr1).
Gaia stops at G ~ 21, so Gaia-empty fields still hold faint galaxies in deep images.
4. Rank by distance to the nearest source and pick the best --n, at least 2 cutout sizes
   apart from each other.
5. Verify: recount catalogue sources inside each chosen cutout (must be 0), and write the CSV
   (id, ra_deg, dec_deg, nearest_source_arcsec = distance to the closest source edge,
   sources_inside). Then run start_batch_cutouts on it and
   check the pixels: inspect-cutouts' cutout_qc.py --blank.

Unique backgrounds (--registry): every picked position is appended to the registry CSV
(id, ra_deg, dec_deg, size_arcsec, archive, created_utc), and later runs with the same
registry skip any position whose cutout could overlap one already in it (centres closer
than (size_new + size_old) / sqrt(2), which rules out shared pixels at any rotation).
IDs continue the registry's numbering, so they stay unique within the project. Use one
registry per project; it is the record of which sky each background came from.

"Empty" only means "nothing catalogued brighter than the limit"; fainter sources and
diffuse light can still be there. Say so when reporting.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.table import Table

from agentic_astronomer.archives import get_archive
from agentic_astronomer.core.coords import parse_target

MER_TABLES = {"euclid-dr1": "dr1.mer_catalogue_wide_survey", "euclid-q1": "q1.mer_catalogue"}
MAX_ROWS = 200_000
MER_PIXEL_ARCSEC = 0.1  # MER mosaics; segmentation_area is in these pixels


def catalogue(
    archive_name: str, ra: float, dec: float, radius_deg: float, mag_limit: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, str]:
    """(ra, dec, extent_arcsec) of catalogued sources brighter than mag_limit, and a label.

    extent_arcsec is 2 x the isophotal radius for MER sources and a brightness-dependent
    halo radius for Gaia stars, so that a position is kept clear of a large galaxy's or
    bright star's outskirts too.
    """
    circle = f"CIRCLE('ICRS', {ra:.7f}, {dec:.7f}, {radius_deg:.7f})"
    if archive_name in MER_TABLES:
        flux_min = 10 ** ((23.9 - mag_limit) / 2.5)  # microJy
        adql = (
            f"SELECT right_ascension, declination, segmentation_area "
            f"FROM {MER_TABLES[archive_name]} "
            f"WHERE 1 = CONTAINS(POINT('ICRS', right_ascension, declination), {circle}) "
            f"AND spurious_flag = 0 AND flux_segmentation BETWEEN {flux_min:.6f} AND 1000000000"
        )
        result = get_archive(archive_name).query(adql, max_rows=MAX_ROWS)
        cols, label = ("right_ascension", "declination"), f"Euclid MER VIS < {mag_limit:g}"
    else:
        adql = (
            f"SELECT ra, dec, phot_g_mean_mag FROM gaiadr3.gaia_source WHERE 1 = CONTAINS("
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
    src_ra = np.asarray(table[cols[0]], float)
    src_dec = np.asarray(table[cols[1]], float)
    if "segmentation_area" in table.colnames:
        area = np.nan_to_num(np.ma.filled(table["segmentation_area"], 0).astype(float))
        extent = 2 * np.sqrt(np.clip(area, 0, None) / math.pi) * MER_PIXEL_ARCSEC
    elif "phot_g_mean_mag" in table.colnames:
        gmag = np.nan_to_num(np.ma.filled(table["phot_g_mean_mag"], 99).astype(float), nan=99)
        extent = gaia_halo_arcsec(gmag)
    else:
        extent = np.zeros(len(src_ra))
    return src_ra, src_dec, extent, label


REGISTRY_FIELDS = ["id", "ra_deg", "dec_deg", "size_arcsec", "archive", "created_utc"]


def read_registry(path: Path | None) -> list[dict[str, str]]:
    if path is None or not path.exists():
        return []
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


def overlaps_registry(ra: float, dec: float, size: float, used: list[dict[str, str]]) -> bool:
    """True if a size x size cutout at (ra, dec) could share pixels with a used one."""
    if not used:
        return False
    ura = np.array([float(r["ra_deg"]) for r in used])
    udec = np.array([float(r["dec_deg"]) for r in used])
    usize = np.array([float(r["size_arcsec"]) for r in used])
    sep = SkyCoord(ra * u.deg, dec * u.deg).separation(SkyCoord(ura * u.deg, udec * u.deg))
    return bool(np.any(sep.arcsec < (size + usize) / math.sqrt(2)))


def next_number(used: list[dict[str, str]]) -> int:
    numbers = [
        int(r["id"].rsplit("_", 1)[-1]) for r in used if r["id"].rsplit("_", 1)[-1].isdigit()
    ]
    return max(numbers, default=0) + 1


def gaia_halo_arcsec(gmag: np.ndarray) -> np.ndarray:
    """Rough radius (arcsec) to keep clear of a star of Gaia G magnitude gmag."""
    return np.minimum(300.0, 30.0 * 10 ** (-0.2 * (np.asarray(gmag, float) - 10.0)))


def clearance(
    gx: np.ndarray, gy: np.ndarray, sx: np.ndarray, sy: np.ndarray, extent: np.ndarray
) -> np.ndarray:
    """For each grid point, min over sources of (distance - source extent), in arcsec."""
    out = np.full(gx.shape, np.inf)
    if not len(sx):
        return out
    for start in range(0, len(gx), 500):
        dx = gx[start : start + 500, None] - sx[None, :]
        dy = gy[start : start + 500, None] - sy[None, :]
        out[start : start + 500] = (np.sqrt(dx**2 + dy**2) - extent[None, :]).min(axis=1)
    return out


def sources_touching(
    x: float, y: float, size: float, sx: np.ndarray, sy: np.ndarray, extent: np.ndarray
) -> int:
    """Catalogued sources whose extent reaches into the size x size box centred on (x, y)."""
    reach = size / 2 + extent
    return int(np.sum((np.abs(sx - x) <= reach) & (np.abs(sy - y) <= reach)))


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
    parser.add_argument(
        "--registry",
        type=Path,
        help="project CSV of positions already used; new picks avoid them and are appended",
    )
    args = parser.parse_args()
    used = read_registry(args.registry)
    if used:
        print(f"Registry {args.registry}: {len(used)} positions already used in this project.")

    centre = parse_target(args.centre).coord
    ra0, dec0 = float(centre.ra.deg), float(centre.dec.deg)
    radius = args.field_arcmin / 2 / 60.0
    src_ra, src_dec, extent, label = catalogue(args.archive, ra0, dec0, radius, args.mag_limit)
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
    nearest = clearance(gx, gy, sx, sy, extent)
    need = args.size / math.sqrt(2) + 1.0
    candidates = np.flatnonzero(nearest > need)
    archive = get_archive(args.archive)
    picked: list[int] = []
    skipped_used = 0
    for i in candidates[np.argsort(-nearest[candidates])]:
        if len(picked) == args.n:
            break
        if any(math.hypot(gx[i] - gx[j], gy[i] - gy[j]) < 2 * args.size for j in picked):
            continue
        ra_i, dec_i = ra0 + gx[i] / 3600 / cosd, dec0 + gy[i] / 3600
        if overlaps_registry(ra_i, dec_i, args.size, used):
            skipped_used += 1
            continue
        coord = SkyCoord(ra_i * u.deg, dec_i * u.deg)
        if archive.check_coverage(coord, args.size).covered is False:
            continue
        picked.append(int(i))

    rows = []
    first = next_number(used) if args.registry else 1
    width = 4 if args.registry else 2
    for k, i in enumerate(picked, start=first):
        ra, dec = ra0 + gx[i] / 3600 / cosd, dec0 + gy[i] / 3600
        inside_count = sources_touching(gx[i], gy[i], args.size, sx, sy, extent)
        rows.append(
            [f"empty_{k:0{width}d}", f"{ra:.7f}", f"{dec:.7f}", f"{nearest[i]:.1f}", inside_count]
        )
    with open(args.out, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "ra_deg", "dec_deg", "nearest_source_arcsec", "sources_inside"])
        writer.writerows(rows)

    if args.registry and rows:
        new = not args.registry.exists()
        args.registry.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with open(args.registry, "a", newline="") as fh:
            writer = csv.writer(fh)
            if new:
                writer.writerow(REGISTRY_FIELDS)
            for r in rows:
                writer.writerow([r[0], r[1], r[2], f"{args.size:g}", args.archive, stamp])
        print(
            f"Skipped {skipped_used} positions overlapping earlier ones; registry now has "
            f"{len(used) + len(rows)} positions ({args.registry})."
        )
    print(
        f'{len(candidates)} grid points are > {need:.1f}" from every source edge; picked '
        f'{len(rows)} (>= {2 * args.size:g}" apart). Verification: '
        f"{sum(r[4] == 0 for r in rows)}/{len(rows)} touch no catalogued source."
    )
    if len(rows) < args.n:
        print(
            f"Only {len(rows)} of {args.n} found: use a larger field, another --centre (same "
            "--registry), a smaller cutout or "
            "a brighter magnitude limit.",
            file=sys.stderr,
        )
    print(f"Wrote {args.out}")
    return 0 if len(rows) == args.n else 2


if __name__ == "__main__":
    raise SystemExit(main())
