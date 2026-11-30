"""VizieR, hips2fits, MAST and SIMBAD with fakes (no network)."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import requests
from astropy import units as u
from astropy.coordinates import SkyCoord
from astropy.io import fits
from astropy.table import Table
from astroquery.utils.commons import TableList

from agentic_astronomer.archives import get_archive, hips2fits, vizier
from agentic_astronomer.archives.hips2fits import Hips2Fits, resolve_survey
from agentic_astronomer.archives.mast import Mast, _hap_filter, _parse_band
from agentic_astronomer.archives.simbad import Simbad
from agentic_astronomer.archives.vizier import VizieR
from agentic_astronomer.core.auth import Credentials
from agentic_astronomer.core.coverage import AllSky, DecRange
from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    AuthenticationFailedError,
    InvalidQueryError,
    OutsideCoverageError,
)
from agentic_astronomer.core.provenance import read_provenance
from fakes import FakeTapService, factory, sources_table, write_cutout_fits

M31 = SkyCoord(10.6847 * u.deg, 41.269 * u.deg)


@pytest.fixture(autouse=True)
def output_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("AGENTIC_ASTRONOMER_OUTPUT", str(tmp_path / "out"))
    return tmp_path / "out"


def test_all_archives_registered() -> None:
    from agentic_astronomer.archives import archive_names

    assert set(archive_names()) >= {
        "euclid-dr1",
        "euclid-q1",
        "gaia",
        "hips2fits",
        "mast",
        "simbad",
        "vizier",
    }


# --- VizieR ------------------------------------------------------------------------------


class FakeVizier:
    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, str, list[str], int]] = []

    def __call__(
        self,
        server: str,
        catalog: str,
        coord: SkyCoord,
        radius: float,
        columns: list[str],
        row_limit: int,
    ) -> Any:
        self.calls.append((server, catalog, columns, row_limit))
        answer = self.answers[server]
        if isinstance(answer, Exception):
            raise answer
        return answer


def table_list(*names: str) -> TableList:
    return TableList([(n, Table({"_r": [0.01, 0.02], "RA_ICRS": [10.68, 10.69]})) for n in names])


def viz(answers: dict[str, Any]) -> tuple[VizieR, FakeVizier]:
    fake = FakeVizier(answers)
    archive = VizieR(query_fn=fake)
    archive._coverages["I/355/gaiadr3"] = AllSky()
    return archive, fake


def test_vizier_requires_catalogue() -> None:
    archive, _ = viz({})
    with pytest.raises(InvalidQueryError, match="I/355/gaiadr3"):
        archive.cone_search(M31, 10)


def test_vizier_cone_search() -> None:
    archive, fake = viz({vizier.SERVERS[0]: table_list("I/355/gaiadr3")})
    result = archive.cone_search(M31, 10, table="I/355/gaiadr3", max_rows=5)
    assert result.n_rows == 2
    server, catalog, columns, row_limit = fake.calls[0]
    assert (server, catalog, row_limit) == (vizier.SERVERS[0], "I/355/gaiadr3", 6)
    assert columns == ["*", "+_r"]
    prov = read_provenance(result.path)
    assert prov.release == "I/355/gaiadr3"
    assert "Ochsenbein" in str(prov.citation)


def test_vizier_fails_over_to_mirror() -> None:
    archive, _ = viz(
        {
            vizier.SERVERS[0]: requests.HTTPError("404 Not Found"),
            vizier.SERVERS[1]: table_list("I/355/gaiadr3"),
        }
    )
    result = archive.cone_search(M31, 10, table="I/355/gaiadr3")
    assert result.n_rows == 2
    assert "Served by vizier.cfa.harvard.edu" in result.notes[-1]


def test_vizier_all_servers_down() -> None:
    archive, _ = viz({s: requests.ConnectionError("down") for s in vizier.SERVERS})
    with pytest.raises(ArchiveUnavailableError):
        archive.cone_search(M31, 10, table="I/355/gaiadr3")


def test_vizier_multiple_tables_note() -> None:
    archive, _ = viz({vizier.SERVERS[0]: table_list("J/x/t1", "J/x/t2")})
    archive._coverages["J/x"] = AllSky()
    result = archive.cone_search(M31, 10, table="J/x")
    assert any("has 2 tables" in n for n in result.notes)


def test_vizier_unknown_catalogue_note(monkeypatch: pytest.MonkeyPatch) -> None:
    archive, _ = viz({vizier.SERVERS[0]: TableList([])})
    archive._coverages["X/1/nope"] = AllSky()
    monkeypatch.setattr(vizier, "mocserver_record", lambda dataset_id: None)
    result = archive.cone_search(M31, 10, table="X/1/nope")
    assert result.n_rows == 0
    assert any("not a known VizieR table ID" in n for n in result.notes)


def test_vizier_outside_catalogue_footprint() -> None:
    archive, fake = viz({vizier.SERVERS[0]: table_list("cat")})
    archive._coverages["south/cat"] = DecRange(-90, 0, "southern catalogue")
    with pytest.raises(OutsideCoverageError, match="vizier south/cat"):
        archive.cone_search(M31, 10, table="south/cat")
    assert fake.calls == []


# --- hips2fits ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(
        self, status: int, content: bytes = b"", ctype: str = "application/fits", text: str = ""
    ) -> None:
        self.status_code = status
        self.content = content
        self.headers = {"content-type": ctype}
        self.text = text


def fits_bytes(n: int = 32) -> bytes:
    buf = io.BytesIO()
    path = Path("unused")
    del path
    hdu = fits.PrimaryHDU(np.ones((n, n), dtype=np.float32))
    hdu.header["CTYPE1"], hdu.header["CTYPE2"] = "RA---TAN", "DEC--TAN"
    hdu.header["CRVAL1"], hdu.header["CRVAL2"] = 10.6847, 41.269
    hdu.header["CRPIX1"] = hdu.header["CRPIX2"] = (n + 1) / 2
    hdu.header["CDELT1"], hdu.header["CDELT2"] = -1 / 3600, 1 / 3600
    hdu.writeto(buf)
    return buf.getvalue()


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.params: list[dict[str, Any]] = []

    def get(self, url: str, params: dict[str, Any], timeout: float) -> FakeResponse:
        self.params.append(params)
        return self.response


RECORD = {
    "ID": "CDS/P/DSS2/red",
    "hips_pixel_scale": "2.236E-4",  # 0.805 arcsec/px
    "dataproduct_type": "image",
    "obs_title": "DSS2 Red (F+R)",
    "obs_copyright": "Digitized Sky Survey - STScI/NASA",
}


@pytest.fixture
def record(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    rec = dict(RECORD)
    monkeypatch.setattr(hips2fits, "mocserver_record", lambda dataset_id: rec)
    return rec


def hips(response: FakeResponse) -> tuple[Hips2Fits, FakeSession]:
    session = FakeSession(response)
    archive = Hips2Fits(session=session)
    archive._coverages["CDS/P/DSS2/red"] = AllSky()
    return archive, session


@pytest.mark.parametrize(
    ("band", "expected"),
    [
        ("DSS2-red", "CDS/P/DSS2/red"),
        ("dss2-RED", "CDS/P/DSS2/red"),
        ("CDS/P/Foo/bar", "CDS/P/Foo/bar"),
        ("panstarrs-g", "CDS/P/PanSTARRS/DR1/g"),
    ],
)
def test_resolve_survey(band: str, expected: str) -> None:
    assert resolve_survey(band) == expected


@pytest.mark.parametrize("band", [None, "", "SDSS-u"])
def test_resolve_survey_errors(band: str | None) -> None:
    with pytest.raises(InvalidQueryError):
        resolve_survey(band)


def test_hips_cutout_native_sampling(record: dict[str, Any]) -> None:
    archive, session = hips(FakeResponse(200, fits_bytes()))
    result = archive.cutout(M31, 60, band="DSS2-red")
    params = session.params[0]
    assert params["hips"] == "CDS/P/DSS2/red"
    assert params["width"] == params["height"] == 75  # 60 / 0.805 arcsec
    assert params["fov"] == pytest.approx(60 / 3600)
    assert result.path.is_file()
    prov = read_provenance(result.path)
    assert prov.extra["survey"]["obs_copyright"] == "Digitized Sky Survey - STScI/NASA"
    assert prov.release == "DSS2 Red (F+R)"


def test_hips_large_cutout_is_capped_with_note(record: dict[str, Any]) -> None:
    archive, session = hips(FakeResponse(200, fits_bytes()))
    result = archive.cutout(M31, 3600, band="DSS2-red")
    assert session.params[0]["width"] == 2048
    assert any("Resampled to 2048 px" in n for n in result.notes)


def test_hips_errors(record: dict[str, Any]) -> None:
    archive, _ = hips(FakeResponse(400, ctype="application/json", text='{"title":"Unknown HiPS"}'))
    with pytest.raises(InvalidQueryError, match="Unknown HiPS"):
        archive.cutout(M31, 60, band="DSS2-red")
    archive, _ = hips(FakeResponse(503))
    with pytest.raises(ArchiveUnavailableError):
        archive.cutout(M31, 60, band="DSS2-red")
    with pytest.raises(InvalidQueryError, match="size_arcsec"):
        archive.cutout(M31, 0, band="DSS2-red")


def test_hips_catalogue_is_not_an_image(record: dict[str, Any]) -> None:
    record["dataproduct_type"] = "catalog"
    archive, _ = hips(FakeResponse(200, fits_bytes()))
    with pytest.raises(InvalidQueryError, match="not an image survey"):
        archive.cutout(M31, 60, band="DSS2-red")


def test_hips_unknown_survey(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hips2fits, "mocserver_record", lambda dataset_id: None)
    archive, _ = hips(FakeResponse(200, fits_bytes()))
    with pytest.raises(InvalidQueryError, match="Unknown HiPS survey"):
        archive.cutout(M31, 60, band="CDS/P/NOPE")


def test_hips_outside_survey(record: dict[str, Any]) -> None:
    archive, session = hips(FakeResponse(200, fits_bytes()))
    archive._coverages["CDS/P/DSS2/red"] = DecRange(-90, 0, "south only")
    with pytest.raises(OutsideCoverageError):
        archive.cutout(M31, 60, band="DSS2-red")
    assert session.params == []


# --- MAST --------------------------------------------------------------------------------


def observations_table(n: int = 3) -> Table:
    return Table(
        {
            "obsid": [str(24555503 + i) for i in range(n)],
            "obs_collection": ["HST"] * n,
            "distance": np.arange(n)[::-1].astype(float),
        }
    )


def products_table() -> Table:
    return Table(
        {
            "productFilename": ["a_drz.fits", "a_flt.fits", "a_spt.fits"],
            "dataURI": [
                "mast:HST/product/a_drz.fits",
                "mast:HST/product/a_flt.fits",
                "mast:HST/product/a_spt.fits",
            ],
            "productType": ["SCIENCE", "SCIENCE", "AUXILIARY"],
            "size": [2_000_000, 50_000_000, 10_000],
            "mrp": [True, False, False],
        }
    )


class FakeObservations:
    def __init__(self, products: Table | None = None, token: str = "good") -> None:
        self.products = products_table() if products is None else products
        self.token = token
        self.criteria: dict[str, Any] = {}

    def query_region(self, coord: SkyCoord, radius: Any) -> Table:
        return observations_table()

    def query_criteria(self, **criteria: Any) -> Table:
        self.criteria = criteria
        return observations_table(1)

    def get_product_list(self, obsid: str) -> Table:
        return self.products

    def filter_products(self, products: Table, mrp_only: bool = False, **filters: Any) -> Table:
        if mrp_only:
            return products[products["mrp"]]
        return products[products["productType"] == filters.get("productType", "SCIENCE")]

    def download_products(self, products: Table, download_dir: str, **kwargs: Any) -> Table:
        paths = []
        for name in products["productFilename"]:
            path = Path(download_dir) / name
            path.write_bytes(b"x" * 100)
            paths.append(str(path))
        return Table({"Local Path": paths, "Status": ["COMPLETE"] * len(paths)})

    def list_missions(self) -> list[str]:
        return ["HST", "JWST"]

    def login(self, token: str | None = None) -> None:
        if token != self.token:
            raise RuntimeError("MAST API token invalid!")

    def logout(self) -> None:
        pass


class FakeTesscut:
    def __init__(self, sectors: list[int]) -> None:
        self.sectors = sectors

    def get_sectors(self, coordinates: SkyCoord) -> Table:
        return Table({"sector": self.sectors})

    def download_cutouts(self, coordinates: SkyCoord, size: int, sector: int, path: str) -> Table:
        out = Path(path) / f"tess-s{sector:04d}.fits"
        nt = 20
        cols = fits.ColDefs(
            [
                fits.Column(
                    name="FLUX",
                    format=f"{size * size}E",
                    dim=f"({size},{size})",
                    array=np.ones((nt, size, size), dtype=np.float32),
                )
            ]
        )
        aperture = fits.ImageHDU(np.ones((size, size), dtype=np.int32), name="APERTURE")
        for k, v in {
            "CTYPE1": "RA---TAN",
            "CTYPE2": "DEC--TAN",
            "CRVAL1": coordinates.ra.deg,
            "CRVAL2": coordinates.dec.deg,
            "CRPIX1": (size + 1) / 2,
            "CRPIX2": (size + 1) / 2,
            "CDELT1": -21 / 3600,
            "CDELT2": 21 / 3600,
        }.items():
            aperture.header[k] = v
        fits.HDUList(
            [fits.PrimaryHDU(), fits.BinTableHDU.from_columns(cols, name="PIXELS"), aperture]
        ).writeto(out)
        return Table({"Local Path": [str(out)]})


class FakeHapcut:
    def __init__(self, filters: list[str]) -> None:
        self.filters = filters

    def download_cutouts(self, coordinates: SkyCoord, size: int, path: str) -> Table:
        assert Path(path).is_dir()  # HAPcut does not create it
        paths = []
        for f in self.filters:
            p = Path(path) / f"hst_cutout_skycell-p2159-ra10d6847_acs_wfc_{f.lower()}.fits"
            write_cutout_fits(p, coordinates.ra.deg, coordinates.dec.deg, n=size)
            paths.append(str(p))
        return Table({"Local Path": paths})


def mast(**kwargs: Any) -> Mast:
    return Mast(
        observations=kwargs.get("observations", FakeObservations()),
        tesscut=kwargs.get("tesscut", FakeTesscut([17, 57, 84])),
        hapcut=kwargs.get("hapcut", FakeHapcut(["F435W", "F814W"])),
    )


@pytest.mark.parametrize(
    ("band", "expected"),
    [("TESS", ("TESS", None)), ("tess:57", ("TESS", "57")), ("HST:f814w", ("HST", "F814W"))],
)
def test_parse_band(band: str, expected: tuple[str, str | None]) -> None:
    assert _parse_band(band) == expected


@pytest.mark.parametrize("band", [None, "TESS:abc", "JWST:F200W"])
def test_parse_band_errors(band: str | None) -> None:
    with pytest.raises(InvalidQueryError):
        _parse_band(band)


def test_hap_filter_from_name() -> None:
    assert (
        _hap_filter(Path("hst_cutout_skycell-p2159x11y08-ra10d6847_acs_wfc_f814w.fits")) == "F814W"
    )


def test_mast_search_sorted_with_product_ids() -> None:
    result = mast().search_products(M31, 30)
    table = Table.read(result.path)
    assert list(table["distance"]) == [0.0, 1.0, 2.0]
    assert "product_id" in table.colnames
    assert any("download_product" in n for n in result.notes)


def test_mast_search_with_filters() -> None:
    obs = FakeObservations()
    mast(observations=obs).search_products(M31, 30, filters={"obs_collection": "JWST"})
    assert obs.criteria["obs_collection"] == "JWST"
    assert obs.criteria["radius"].to_value(u.arcsec) == pytest.approx(30)
    with pytest.raises(InvalidQueryError, match="Invalid filter"):
        mast().search_products(M31, 30, filters={"bad key": 1})


def test_mast_download_recommended_products() -> None:
    result = mast().download_product("24555503", max_mb=10)
    assert [f.name for f in result.files] == ["a_drz.fits"]
    assert result.files[0].parent.name == "24555503"
    assert read_provenance(result.files[0]).extra["obsid"] == "24555503"


def test_mast_download_size_check() -> None:
    obs = FakeObservations()
    obs.products["mrp"] = [True, True, False]
    with pytest.raises(InvalidQueryError) as exc:
        mast(observations=obs).download_product("24555503", max_mb=10)
    message = str(exc.value)
    assert "52.0 MB > max_mb=10" in message
    assert "a_flt.fits, 50.0 MB" in message


def test_mast_download_single_file_and_errors() -> None:
    result = mast().download_product("24555503/a_spt.fits", max_mb=1)
    assert result.files[0].name == "a_spt.fits"
    with pytest.raises(InvalidQueryError, match="has no file"):
        mast().download_product("24555503/nope.fits")
    with pytest.raises(InvalidQueryError, match="Unknown product ID"):
        mast().download_product("mast:HST/product/x.fits")
    empty = FakeObservations(products=products_table()[:0])
    with pytest.raises(InvalidQueryError, match="no products in MAST yet"):
        mast(observations=empty).download_product("434566667")


def test_mast_tess_cutout_latest_sector() -> None:
    result = mast().cutout(M31, 105, band="TESS")
    assert result.band == "TESS:84"
    assert result.shape == (20, 5, 5)
    assert result.pixel_scale_arcsec == pytest.approx(21)
    assert any("Other sectors: [17, 57]" in n for n in result.notes)
    assert read_provenance(result.path).release == "TESS sector 84"


def test_mast_tess_errors() -> None:
    with pytest.raises(OutsideCoverageError, match="sectors that do"):
        mast().cutout(M31, 60, band="TESS:5")
    with pytest.raises(OutsideCoverageError, match="has not observed"):
        mast(tesscut=FakeTesscut([])).cutout(M31, 60, band="TESS")
    with pytest.raises(InvalidQueryError, match="limited to 100 px"):
        mast().cutout(M31, 5000, band="TESS")


def test_mast_hst_cutout() -> None:
    result = mast().cutout(M31, 2, band="HST:F814W")
    assert result.band == "HST:F814W"
    assert result.shape == (50, 50)
    assert any("Also available here: F435W" in n for n in result.notes)
    assert not list(result.path.parent.glob("hst_cutout_*"))  # other filters not left behind


def test_mast_hst_without_filter_picks_preferred() -> None:
    result = mast().cutout(M31, 2, band="HST")
    assert result.band == "HST:F814W"
    only_blue = mast(hapcut=FakeHapcut(["F336W", "F435W"])).cutout(M31, 2, band="HST")
    assert only_blue.band == "HST:F435W"


def test_mast_hst_errors() -> None:
    with pytest.raises(InvalidQueryError, match="Available: F435W, F814W"):
        mast().cutout(M31, 2, band="HST:F999W")
    with pytest.raises(OutsideCoverageError):
        mast(hapcut=FakeHapcut([])).cutout(M31, 2, band="HST:F814W")
    with pytest.raises(InvalidQueryError, match="limited to 60"):
        mast().cutout(M31, 120, band="HST:F814W")


def test_mast_token_login() -> None:
    archive = mast()
    archive.login(Credentials(token="good"))
    assert archive.logged_in
    with pytest.raises(AuthenticationFailedError, match="token invalid"):
        mast().login(Credentials(token="bad"))
    assert archive.describe()["login"] == {"method": "token", "required": False}
    assert mast().coverage().kind == "pointed"


def test_mast_status() -> None:
    assert mast().status().available


# --- SIMBAD ------------------------------------------------------------------------------


def test_simbad_cone() -> None:
    service = FakeTapService(sources_table(2))
    urls = [e.url for e in Simbad.endpoints]
    archive = Simbad(factory({urls[0]: service, urls[1]: service}))
    archive.cone_search(M31, 60)
    adql = service.queries[0][0]
    assert "FROM basic" in adql
    assert "main_id" in adql and "otype" in adql
    assert "Wenger" in archive.citation()
    assert get_archive("simbad").endpoints[1].label == "Harvard mirror"
