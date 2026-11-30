from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS

from agentic_astronomer.core.results import ImageResult, TableResult, image_stats


def _table(n: int) -> Table:
    return Table({"ra": np.linspace(10, 11, n), "dec": np.linspace(40, 41, n), "mag": np.ones(n)})


def test_table_from_table_writes_file(tmp_path: Path) -> None:
    result = TableResult.from_table(_table(5), tmp_path / "sub" / "t.ecsv", archive="gaia")
    assert result.path.is_file()
    assert result.n_rows == 5
    assert result.columns == ["ra", "dec", "mag"]
    assert not result.truncated
    assert len(Table.read(result.path)) == 5


def test_table_truncation_is_reported(tmp_path: Path) -> None:
    result = TableResult.from_table(_table(12), tmp_path / "t.fits", max_rows=10)
    assert result.truncated
    assert result.n_rows == 10
    assert len(Table.read(result.path)) == 10
    summary = result.summary()
    assert summary["truncated"] is True
    assert "max_rows=10" in summary["note"]


def test_table_truncated_flag_can_be_set_by_archive(tmp_path: Path) -> None:
    result = TableResult.from_table(_table(3), tmp_path / "t.ecsv", truncated=True)
    assert result.truncated


def test_table_max_rows_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="max_rows"):
        TableResult.from_table(_table(3), tmp_path / "t.ecsv", max_rows=0)


def test_table_summary_is_short_and_json_serialisable(tmp_path: Path) -> None:
    result = TableResult(path=tmp_path / "x.ecsv", n_rows=1, columns=[f"c{i}" for i in range(50)])
    summary = result.summary()
    assert len(summary["columns"]) == 31
    assert summary["columns"][-1] == "... (+20 more)"
    assert summary["n_columns"] == 50
    json.dumps(summary)


def test_image_stats_ignores_nans() -> None:
    data = np.array([[1.0, 2.0], [np.nan, 3.0]])
    stats = image_stats(data)
    assert stats["min"] == 1.0
    assert stats["max"] == 3.0
    assert stats["median"] == 2.0
    assert stats["nan_fraction"] == 0.25


def test_image_stats_all_nan() -> None:
    stats = image_stats(np.full((2, 2), np.nan))
    assert stats["median"] is None
    assert stats["nan_fraction"] == 1.0


def _write_fits(path: Path, *, with_wcs: bool = True, primary_empty: bool = False) -> None:
    data = np.arange(100 * 80, dtype=np.float32).reshape(100, 80)  # ny=100, nx=80
    header = fits.Header()
    if with_wcs:
        wcs = WCS(naxis=2)
        wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
        wcs.wcs.crval = [150.0, 2.0]
        wcs.wcs.crpix = [40.5, 50.5]  # 1-based centre of an 80 x 100 image
        wcs.wcs.cdelt = [-0.1 / 3600, 0.1 / 3600]  # 0.1 arcsec/pixel
        header = wcs.to_header()
    if primary_empty:
        fits.HDUList([fits.PrimaryHDU(), fits.ImageHDU(data, header)]).writeto(path)
    else:
        fits.PrimaryHDU(data, header).writeto(path)


def test_image_from_fits_reads_wcs(tmp_path: Path) -> None:
    path = tmp_path / "cutout.fits"
    _write_fits(path)
    result = ImageResult.from_fits(path, band="VIS", archive="euclid")
    assert result.shape == (100, 80)
    assert result.wcs_center == pytest.approx((150.0, 2.0), abs=1e-6)
    assert result.pixel_scale_arcsec == pytest.approx(0.1)
    summary = result.summary()
    assert summary["size_arcsec"] == [8.0, 10.0]
    assert summary["band"] == "VIS"
    json.dumps(summary)


def test_image_from_fits_finds_first_image_extension(tmp_path: Path) -> None:
    path = tmp_path / "ext.fits"
    _write_fits(path, primary_empty=True)
    assert ImageResult.from_fits(path).shape == (100, 80)


def test_image_without_wcs(tmp_path: Path) -> None:
    path = tmp_path / "nowcs.fits"
    _write_fits(path, with_wcs=False)
    result = ImageResult.from_fits(path)
    assert result.wcs_center is None
    assert result.pixel_scale_arcsec is None
    assert "size_arcsec" not in result.summary()
