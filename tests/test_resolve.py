from __future__ import annotations

from pathlib import Path

import pytest

from agentic_astronomer.core.cache import Cache
from agentic_astronomer.core.errors import NameResolutionError
from agentic_astronomer.core.resolve import ResolvedObject, resolve_name


class Recorder:
    """A fake lookup that records calls and returns a fixed answer."""

    def __init__(self, source: str, answer: ResolvedObject | Exception | None) -> None:
        self.source = source
        self.answer = answer
        self.calls: list[str] = []

    def __call__(self, name: str) -> ResolvedObject | None:
        self.calls.append(name)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _obj(source: str) -> ResolvedObject:
    return ResolvedObject("m31", "M  31", 10.6847, 41.2690, source, "AGN")


def test_simbad_hit_skips_ned(tmp_path: Path) -> None:
    simbad, ned = Recorder("SIMBAD", _obj("SIMBAD")), Recorder("NED", _obj("NED"))
    result = resolve_name("m31", resolvers=[("SIMBAD", simbad), ("NED", ned)], use_cache=False)
    assert result.source == "SIMBAD"
    assert ned.calls == []


def test_falls_back_to_ned_when_simbad_misses() -> None:
    simbad, ned = Recorder("SIMBAD", None), Recorder("NED", _obj("NED"))
    result = resolve_name("m31", resolvers=[("SIMBAD", simbad), ("NED", ned)], use_cache=False)
    assert result.source == "NED"


def test_falls_back_to_ned_when_simbad_errors() -> None:
    simbad = Recorder("SIMBAD", ConnectionError("timed out"))
    ned = Recorder("NED", _obj("NED"))
    result = resolve_name("m31", resolvers=[("SIMBAD", simbad), ("NED", ned)], use_cache=False)
    assert result.source == "NED"


def test_not_found_everywhere_gives_actionable_error() -> None:
    resolvers = [("SIMBAD", Recorder("SIMBAD", None)), ("NED", Recorder("NED", None))]
    with pytest.raises(NameResolutionError) as exc:
        resolve_name("xyzzy", resolvers=resolvers, use_cache=False)
    message = str(exc.value)
    assert "SIMBAD: not found" in message
    assert "NED: not found" in message
    assert "spelling" in message


def test_service_errors_suggest_retry() -> None:
    resolvers = [
        ("SIMBAD", Recorder("SIMBAD", ConnectionError("503"))),
        ("NED", Recorder("NED", None)),
    ]
    with pytest.raises(NameResolutionError, match="try again"):
        resolve_name("m31", resolvers=resolvers, use_cache=False)


def test_multiline_service_errors_are_shortened() -> None:
    error = ConnectionError("Unable to access the endpoint at:\n- url: 404\nThis could mean...")
    resolvers = [("SIMBAD", Recorder("SIMBAD", error)), ("NED", Recorder("NED", None))]
    with pytest.raises(NameResolutionError) as exc:
        resolve_name("m31", resolvers=resolvers, use_cache=False)
    assert "\n" not in str(exc.value)
    assert "Unable to access the endpoint at)" in str(exc.value)


def test_empty_name() -> None:
    with pytest.raises(NameResolutionError):
        resolve_name("  ", use_cache=False)


def test_result_is_cached(tmp_path: Path) -> None:
    cache = Cache(tmp_path)
    simbad = Recorder("SIMBAD", _obj("SIMBAD"))
    first = resolve_name("M31", resolvers=[("SIMBAD", simbad)], cache=cache)
    # Different spacing / case normalises to the same cache entry.
    second = resolve_name(" m31 ", resolvers=[("SIMBAD", simbad)], cache=cache)
    assert simbad.calls == ["M31"]
    assert second.ra_deg == first.ra_deg
    assert second.query == " m31 "


def test_default_cache_uses_env_var(isolated_cache: Path) -> None:
    simbad = Recorder("SIMBAD", _obj("SIMBAD"))
    resolve_name("M31", resolvers=[("SIMBAD", simbad)])
    assert list(isolated_cache.rglob("*.json"))


def test_coord_property() -> None:
    coord = _obj("SIMBAD").coord
    assert coord.frame.name == "icrs"
    assert coord.ra.deg == pytest.approx(10.6847)


@pytest.mark.remote
def test_live_resolve_m31() -> None:
    result = resolve_name("M31", use_cache=False)
    assert result.source in {"SIMBAD", "NED"}  # NED answers when SIMBAD is down
    assert result.ra_deg == pytest.approx(10.6847, abs=0.01)
    assert result.dec_deg == pytest.approx(41.2690, abs=0.01)


@pytest.mark.parametrize(
    "name", ["Euclid Deep Field South", "EDF-S", "edfs", " euclid deep field south "]
)
def test_euclid_fields_resolve_without_services(name: str) -> None:
    def no_service(n: str) -> ResolvedObject:
        raise AssertionError("must not query a service")

    result = resolve_name(name, resolvers=[("SIMBAD", no_service)], use_cache=False)
    assert result.ra_deg == pytest.approx(61.241)
    assert result.source == "built-in field list"
