"""Offline tests for the helper scripts shipped with the skills."""

from __future__ import annotations

import csv
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest
from astropy.io import fits
from astropy.wcs import WCS

SKILLS = Path(__file__).resolve().parents[1] / "skills"


def load(relative: str) -> ModuleType:
    path = SKILLS / relative
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


qc = load("inspect-cutouts/scripts/cutout_qc.py")
empty = load("cutout-dataset/scripts/find_empty_positions.py")


def sky(n: int = 101, seed: int = 0) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, 1.0, (n, n)).astype(np.float32)


def add_blob(data: np.ndarray, x: int, y: int, sigma: float, peak: float) -> np.ndarray:
    yy, xx = np.mgrid[: data.shape[0], : data.shape[1]]
    return data + peak * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma**2))


def write_cutout(path: Path, data: np.ndarray, image_kind: str = "MER mosaic") -> None:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [61.0, -48.0]
    wcs.wcs.crpix = [(data.shape[1] + 1) / 2, (data.shape[0] + 1) / 2]
    wcs.wcs.cdelt = [-0.1 / 3600, 0.1 / 3600]
    fits.PrimaryHDU(data, header=wcs.to_header()).writeto(path)
    side = {"query": {"ra_deg": 61.0, "dec_deg": -48.0, "image_kind": image_kind}}
    path.with_name(path.name + ".provenance.json").write_text(json.dumps(side))


def test_source_fractions_empty_faint_and_dominant() -> None:
    largest, total = qc.source_fractions(sky())
    assert largest == 0.0 and total == 0.0
    faint = qc.source_fractions(add_blob(sky(), 30, 30, 1.5, 4.0))[0]
    big = qc.source_fractions(add_blob(sky(), 50, 50, 12.0, 50.0))[0]
    assert 0 < faint < 0.02
    assert big > 0.05


def test_is_truncated_ignores_rounding() -> None:
    assert not qc.is_truncated("301x302", "301x301")
    assert not qc.is_truncated("199x201", "201x201")
    assert qc.is_truncated("150x201", "201x201")
    assert qc.is_truncated("3x201x201", "201x201")


def run_qc(folder: Path, *args: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, dict]:
    monkeypatch.setattr(sys, "argv", ["cutout_qc.py", str(folder), *args])
    assert qc.main() == 0
    with open(folder / "qc.csv") as fh:
        return {row["id"]: row for row in csv.DictReader(fh)}


def test_blank_mode_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_cutout(tmp_path / "blank.fits", sky(seed=1))
    write_cutout(tmp_path / "faint.fits", add_blob(sky(seed=2), 30, 30, 1.5, 4.0))
    write_cutout(tmp_path / "star.fits", add_blob(sky(seed=3), 50, 50, 2.0, 5000.0))
    write_cutout(tmp_path / "galaxy.fits", add_blob(sky(seed=4), 50, 50, 12.0, 50.0))
    write_cutout(tmp_path / "stack.fits", sky(seed=5), image_kind="observation stack")

    rows = run_qc(tmp_path, "--blank", monkeypatch=monkeypatch)
    assert rows["blank"]["suggested_flags"] == ""
    assert rows["faint"]["suggested_flags"] == ""
    assert "not_blank" in rows["star"]["suggested_flags"]
    assert "not_blank" in rows["galaxy"]["suggested_flags"]
    assert rows["stack"]["suggested_flags"] == "stack"
    assert float(rows["blank"]["pixel_scale_arcsec"]) == pytest.approx(0.1)

    rows = run_qc(tmp_path, monkeypatch=monkeypatch)
    assert "no_source" in rows["blank"]["suggested_flags"]
    assert "not_blank" not in rows["star"]["suggested_flags"]


def test_clearance_accounts_for_source_size() -> None:
    gx, gy = np.array([0.0, 0.0]), np.array([0.0, 50.0])
    sx, sy = np.array([20.0]), np.array([0.0])
    point = empty.clearance(gx, gy, sx, sy, np.array([0.0]))
    large = empty.clearance(gx, gy, sx, sy, np.array([15.0]))
    assert point[0] == pytest.approx(20.0)
    assert large[0] == pytest.approx(5.0)
    assert np.all(np.isinf(empty.clearance(gx, gy, np.array([]), np.array([]), np.array([]))))


def test_sources_touching_counts_extended_sources() -> None:
    sx, sy = np.array([14.0, 40.0]), np.array([0.0, 0.0])
    assert empty.sources_touching(0.0, 0.0, 22.4, sx, sy, np.array([0.0, 0.0])) == 0
    assert empty.sources_touching(0.0, 0.0, 22.4, sx, sy, np.array([5.0, 0.0])) == 1


def test_registry_prevents_overlap_and_continues_ids(tmp_path: Path) -> None:
    registry = tmp_path / "blank_registry.csv"
    assert empty.read_registry(registry) == []
    used = [
        {"id": "empty_0007", "ra_deg": "61.0", "dec_deg": "-48.0", "size_arcsec": "22.4"},
        {"id": "empty_0003", "ra_deg": "62.0", "dec_deg": "-48.0", "size_arcsec": "22.4"},
    ]
    assert empty.next_number(used) == 8
    assert empty.next_number([]) == 1
    # 30" north: closer than (22.4 + 22.4) / sqrt(2) = 31.7", so it could overlap.
    assert empty.overlaps_registry(61.0, -48.0 + 30 / 3600, 22.4, used)
    assert not empty.overlaps_registry(61.0, -48.0 + 33 / 3600, 22.4, used)
    # A smaller new cutout may sit closer.
    assert not empty.overlaps_registry(61.0, -48.0 + 25 / 3600, 10.0, used)
    assert not empty.overlaps_registry(61.0, -48.0, 22.4, [])


def test_gaia_halo_grows_with_brightness() -> None:
    halo = empty.gaia_halo_arcsec(np.array([3.0, 10.0, 15.0, 21.0]))
    assert halo[0] == 300.0
    assert halo[1] == pytest.approx(30.0)
    assert halo[2] == pytest.approx(3.0)
    assert halo[3] < 0.3
