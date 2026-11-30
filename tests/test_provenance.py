from __future__ import annotations

import json
from pathlib import Path

from agentic_astronomer.core.provenance import (
    Provenance,
    read_provenance,
    sidecar_path,
    software_versions,
    write_provenance,
)


def test_sidecar_path() -> None:
    assert sidecar_path("/data/img.fits") == Path("/data/img.fits.provenance.json")


def test_software_versions_has_required_packages() -> None:
    versions = software_versions()
    for name in ("python", "agentic-astronomer", "astroquery", "astropy"):
        assert name in versions


def test_round_trip(tmp_path: Path) -> None:
    data = tmp_path / "cone.ecsv"
    prov = Provenance(
        archive="gaia",
        query="SELECT TOP 501 * FROM gaiadr3.gaia_source WHERE ...",
        service_url="https://gea.esac.esa.int/tap-server/tap",
        release="Gaia DR3",
        citation="This work has made use of data from the ESA mission Gaia ...",
    )
    path = write_provenance(data, prov)
    assert path == sidecar_path(data)

    raw = json.loads(path.read_text())
    assert raw["archive"] == "gaia"
    assert raw["retrieved_utc"].endswith("Z")
    assert "astropy" in raw["software"]
    assert raw["schema_version"] == 1

    loaded = read_provenance(data)
    assert loaded == prov
    assert read_provenance(path) == prov  # passing the sidecar itself also works


def test_query_can_be_params(tmp_path: Path) -> None:
    prov = Provenance(archive="hips2fits", query={"hips": "DSS2/red", "fov_deg": 0.1})
    write_provenance(tmp_path / "x.fits", prov)
    assert read_provenance(tmp_path / "x.fits").query == {"hips": "DSS2/red", "fov_deg": 0.1}


def test_unknown_fields_are_kept(tmp_path: Path) -> None:
    path = sidecar_path(tmp_path / "x.fits")
    path.write_text(json.dumps({"archive": "gaia", "query": "q", "future_field": 1}))
    assert read_provenance(tmp_path / "x.fits").extra == {"future_field": 1}
