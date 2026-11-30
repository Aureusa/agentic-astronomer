from __future__ import annotations

from collections.abc import Iterator

import pytest
from astropy import units as u
from astropy.coordinates import SkyCoord

from agentic_astronomer.archives import (
    Archive,
    ArchiveStatus,
    Capability,
    check_coverage_all,
    get_archive,
    list_archives,
    register,
    registry,
)
from agentic_astronomer.core.coverage import (
    AllSky,
    Coverage,
    CoverageStatus,
    DecRange,
    PointedCoverage,
)
from agentic_astronomer.core.errors import CapabilityNotSupportedError, UnknownArchiveError


class DummyArchive(Archive):
    name = "dummy"
    title = "Dummy Archive"
    capabilities = frozenset({Capability.CONE_SEARCH})
    bands = ("V",)

    def status(self) -> ArchiveStatus:
        return ArchiveStatus(self.name, True, "ok")

    def citation(self) -> str:
        return "Please cite the dummy."

    def coverage(self) -> Coverage:
        return AllSky()


class CutoutArchive(DummyArchive):
    """Northern-sky survey with cutouts."""

    name = "cutouts"
    capabilities = frozenset({Capability.CUTOUT})
    _coverage = DecRange(0, 90, "northern sky")

    def coverage(self) -> Coverage:
        return self._coverage


class PointedArchive(DummyArchive):
    name = "pointed"
    _coverage = PointedCoverage("HST pointings")

    def coverage(self) -> Coverage:
        return self._coverage


@pytest.fixture(autouse=True)
def clean_registry() -> Iterator[None]:
    classes, instances = dict(registry._classes), dict(registry._instances)
    yield
    registry._classes.clear()
    registry._classes.update(classes)
    registry._instances.clear()
    registry._instances.update(instances)


def test_abstract_methods_required() -> None:
    class Incomplete(Archive):
        name = "incomplete"

    with pytest.raises(TypeError):
        Incomplete()  # type: ignore[abstract]


def test_unsupported_capability_error_is_actionable() -> None:
    archive = DummyArchive()
    coord = SkyCoord(1 * u.deg, 2 * u.deg)
    with pytest.raises(CapabilityNotSupportedError) as exc:
        archive.cutout(coord, 10)
    assert "does not support cutout" in str(exc.value)
    assert "cone_search" in str(exc.value)
    with pytest.raises(CapabilityNotSupportedError):
        archive.query("SELECT 1")


def test_supports_and_describe() -> None:
    archive = DummyArchive()
    assert archive.supports("cone_search")
    assert not archive.supports(Capability.ADQL)
    assert archive.describe() == {
        "name": "dummy",
        "title": "Dummy Archive",
        "capabilities": ["cone_search"],
        "bands": ["V"],
        "coverage": {"type": "all_sky", "description": "all sky", "sky_fraction": 1.0},
    }


def test_status_summary() -> None:
    summary = DummyArchive().status().summary()
    assert summary["available"] is True
    assert summary["checked_utc"].endswith("Z")


def test_register_and_get() -> None:
    register(DummyArchive)
    archive = get_archive("Dummy")
    assert isinstance(archive, DummyArchive)
    assert get_archive("dummy") is archive  # shared instance


def test_register_is_idempotent_but_rejects_clashes() -> None:
    register(DummyArchive)
    register(DummyArchive)

    class Clash(DummyArchive):
        pass

    with pytest.raises(ValueError, match="already registered"):
        register(Clash)


def test_register_requires_lowercase_name() -> None:
    class Bad(DummyArchive):
        name = "Bad"

    with pytest.raises(ValueError, match="lowercase"):
        register(Bad)


def test_unknown_archive_lists_available() -> None:
    register(DummyArchive)
    with pytest.raises(UnknownArchiveError) as exc:
        get_archive("nope")
    assert "dummy" in str(exc.value)
    assert not str(exc.value).startswith("'")


def test_list_archives_filters_by_capability() -> None:
    register(DummyArchive)
    register(CutoutArchive)
    names = [a["name"] for a in list_archives()]
    assert {"dummy", "cutouts"} <= set(names)
    cutout_names = [a["name"] for a in list_archives("cutout")]
    assert "cutouts" in cutout_names
    assert "dummy" not in cutout_names


def test_check_coverage_names_the_archive() -> None:
    check = CutoutArchive().check_coverage(SkyCoord(10 * u.deg, -45 * u.deg))
    assert check.status is CoverageStatus.OUTSIDE
    assert check.archive == "cutouts"
    assert check.message.startswith("cutouts: ")
    assert check.summary()["archive"] == "cutouts"


def test_coverage_is_required() -> None:
    class NoCoverage(Archive):
        name = "nocoverage"

        def status(self) -> ArchiveStatus:
            return ArchiveStatus(self.name, True)

        def citation(self) -> str:
            return ""

    with pytest.raises(TypeError):
        NoCoverage()  # type: ignore[abstract]


def test_check_coverage_all_orders_best_first() -> None:
    for cls in (DummyArchive, CutoutArchive, PointedArchive):
        register(cls)
    south = SkyCoord(10 * u.deg, -45 * u.deg)
    checks = [c for c in check_coverage_all(south) if c.archive in {"dummy", "cutouts", "pointed"}]
    assert [(c.archive, c.status) for c in checks] == [
        ("dummy", CoverageStatus.INSIDE),
        ("pointed", CoverageStatus.UNKNOWN),
        ("cutouts", CoverageStatus.OUTSIDE),
    ]
    kept = {c.archive for c in check_coverage_all(south, include_outside=False)}
    assert "cutouts" not in kept
    only_cutout = [c.archive for c in check_coverage_all(south, capability="cutout")]
    assert "cutouts" in only_cutout
    assert "dummy" not in only_cutout
