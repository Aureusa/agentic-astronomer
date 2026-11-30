from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.core.cache import Cache, cache_key, default_cache_dir


def test_default_dir_from_env(isolated_cache: Path) -> None:
    assert default_cache_dir() == isolated_cache
    assert Cache().root == isolated_cache


def test_default_dir_without_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AGENTIC_ASTRONOMER_CACHE")
    assert default_cache_dir() == Path("~/.cache/agentic-astronomer").expanduser()


def test_key_is_stable_and_order_independent() -> None:
    a = cache_key("gaia", {"ra": 10.0, "dec": 41.0, "radius": 5})
    b = cache_key("Gaia", {"radius": 5, "dec": 41.0, "ra": 10.0})
    assert a == b
    assert len(a) == 64
    assert cache_key("gaia", {"ra": 10.0, "dec": 41.0, "radius": 6}) != a
    assert cache_key("mast", {"ra": 10.0, "dec": 41.0, "radius": 5}) != a


def test_key_handles_astro_types() -> None:
    coord = SkyCoord(10 * u.deg, 41 * u.deg)
    params = {
        "coord": coord,
        "size": 30 * u.arcsec,
        "bands": {"VIS", "Y"},
        "n": np.int64(3),
        "out": Path("/x"),
    }
    assert cache_key("euclid", params) == cache_key("euclid", dict(params))
    # Same position in another frame hashes the same.
    assert cache_key("euclid", {"coord": coord.galactic}) == cache_key("euclid", {"coord": coord})


def test_key_rejects_unhashable_objects() -> None:
    with pytest.raises(TypeError, match="cannot hash"):
        cache_key("gaia", {"thing": object()})


def test_put_and_get(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "cache")
    params = {"ra": 1.0}
    assert cache.get("gaia", params, ".fits") is None
    src = tmp_path / "download.fits"
    src.write_bytes(b"data")
    cached = cache.put("gaia", params, src, ".fits")
    assert cached == cache.get("gaia", params, ".fits")
    assert cached.read_bytes() == b"data"
    assert src.exists()  # copied, not moved
    assert not list(cached.parent.glob(".tmp-*"))


def test_put_move(tmp_path: Path) -> None:
    cache = Cache(tmp_path / "cache")
    src = tmp_path / "download.fits"
    src.write_bytes(b"data")
    cache.put("gaia", {"ra": 1.0}, src, ".fits", move=True)
    assert not src.exists()


def test_json_round_trip_and_corrupt_entry(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    cache.put_json("resolve", {"name": "m31"}, {"ra": 10.68})
    assert cache.get_json("resolve", {"name": "m31"}) == {"ra": 10.68}
    cache.path_for("resolve", {"name": "m31"}, ".json").write_text("{not json")
    assert cache.get_json("resolve", {"name": "m31"}) is None


def test_archive_name_is_sanitised(tmp_path: Path) -> None:
    path = Cache(tmp_path).path_for("../../etc", {"a": 1})
    assert tmp_path in path.parents


def test_clear(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    cache.put_json("gaia", {"a": 1}, 1)
    cache.put_json("mast", {"a": 1}, 1)
    cache.clear("gaia")
    assert cache.get_json("gaia", {"a": 1}) is None
    assert cache.get_json("mast", {"a": 1}) == 1
    cache.clear()
    assert not tmp_path.exists()
