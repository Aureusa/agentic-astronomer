"""Prepare fixtures and ground truth for an eval run (needs the network).

python evals/prepare.py <run_dir>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from astropy.io import fits


def main() -> int:
    run = Path(sys.argv[1]).resolve()
    fixtures = run / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)

    from agentic_astronomer.archives import get_archive
    from agentic_astronomer.core.batch import BatchSpec, run_batch_cutouts
    from agentic_astronomer.core.coords import parse_target

    gt: dict = {
        "targets": json.loads(
            (Path(__file__).parent / "fixtures" / "targets_expected.json").read_text()
        )
    }

    # B1: the 40-object EDF-South VIS batch (8 arcsec), as on 2026-11-30.
    dr1 = get_archive("euclid-dr1")
    cone = dr1.cone_search(
        parse_target("61.24 -48.42").coord, 90, max_rows=40, out_dir=fixtures / "cone"
    )
    summary = run_batch_cutouts(
        BatchSpec(
            sources=str(cone.path),
            archive="euclid-dr1",
            size_arcsec=8,
            band="VIS",
            id_col="object_id",
            name="edfs40",
            out_dir=str(fixtures),
        )
    )
    gt["edfs40_dir"] = str(summary.batch_dir)
    saturated = []
    for path in sorted(summary.batch_dir.glob("*.fits")):
        data = fits.getdata(path)
        # Euclid MER mosaics set saturated cores to exactly 0 (shown black in quick-looks).
        if np.mean(data == 0) > 0.001 or np.mean(~np.isfinite(data)) > 0.001:
            saturated.append(path.stem)
    gt["saturated_ids"] = saturated

    # C4: is NGC 6505 in DR1?
    target = parse_target("NGC 6505")
    gt["ngc6505"] = target.summary()
    gt["ngc6505_dr1"] = dr1.check_coverage(target.coord).status.value

    add_new_cases(gt, fixtures)
    (run / "ground_truth.json").write_text(json.dumps(gt, indent=2))
    print(json.dumps({k: v for k, v in gt.items() if k != "targets"}, indent=2))
    return 0


def add_new_cases(gt: dict, fixtures: Path) -> None:
    """Ground truth for C5 (target positions), X1 (cross-match) and Z1 (Walmsley catalogue)."""
    from astropy import units as u
    from astropy.coordinates import SkyCoord
    from astropy.table import Table

    from agentic_astronomer.archives import get_archive
    from agentic_astronomer.core.resolve import KNOWN_FIELDS, resolve_name
    from agentic_astronomer.data.zenodo import download_record_file

    gt["c5_targets"] = {}
    for name in ("M51", "NGC 1300", "Abell 1689"):
        obj = resolve_name(name)
        gt["c5_targets"][name] = [obj.ra_deg, obj.dec_deg]

    _, ra0, dec0 = KNOWN_FIELDS["edf-s"]
    centre = SkyCoord(ra0 * u.deg, dec0 * u.deg)
    eu = Table.read(
        get_archive("euclid-dr1")
        .cone_search(
            centre,
            300,
            max_rows=50000,
            columns=["object_id", "right_ascension", "declination"],
            out_dir=fixtures / "x1",
        )
        .path
    )
    ga = Table.read(
        get_archive("gaia")
        .cone_search(
            centre, 301, max_rows=50000, columns=["source_id", "ra", "dec"], out_dir=fixtures / "x1"
        )
        .path
    )
    ec = SkyCoord(eu["right_ascension"], eu["declination"], unit="deg")
    gc = SkyCoord(ga["ra"], ga["dec"], unit="deg")
    _, sep, _ = ec.match_to_catalog_sky(gc)
    gt["x1_matches"] = int((sep.arcsec < 1.0).sum())
    gt["x1_counts"] = {"euclid": len(eu), "gaia": len(ga)}

    gt["z1_catalogue"] = str(
        download_record_file("15106473", "morphology_catalogue.parquet", out_dir=fixtures).path
    )


if __name__ == "__main__":
    raise SystemExit(main())
