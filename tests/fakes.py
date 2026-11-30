"""Fakes for archive clients, so archive logic can be tested without the network."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from astropy.io import fits
from astropy.table import Table
from astropy.wcs import WCS


class FakeResult:
    def __init__(self, table: Table) -> None:
        self._table = table

    def to_table(self) -> Table:
        return self._table


class FakeTapService:
    """Answers ``search`` with a fixed table, a callable's result, or an exception."""

    def __init__(self, answer: Table | Exception | Callable[[str], Table]) -> None:
        self.answer = answer
        self.queries: list[tuple[str, int | None]] = []

    def search(self, adql: str, maxrec: int | None = None) -> FakeResult:
        self.queries.append((adql, maxrec))
        if isinstance(self.answer, Exception):
            raise self.answer
        if callable(self.answer):
            return FakeResult(self.answer(adql))
        return FakeResult(self.answer)


def factory(services: dict[str, FakeTapService]) -> Callable[[str], FakeTapService]:
    """A service factory mapping endpoint URL -> fake service."""

    def make(url: str) -> FakeTapService:
        return services[url]

    return make


def sources_table(n: int, ra: float = 61.24, dec: float = -48.42) -> Table:
    return Table(
        {
            "source_id": np.arange(n, dtype=np.int64),
            "ra": np.full(n, ra),
            "dec": np.full(n, dec),
            "dist_arcsec": np.linspace(0, 5, n),
        }
    )


def write_cutout_fits(path: Path, ra: float, dec: float, n: int = 41) -> None:
    wcs = WCS(naxis=2)
    wcs.wcs.ctype = ["RA---TAN", "DEC--TAN"]
    wcs.wcs.crval = [ra, dec]
    wcs.wcs.crpix = [(n + 1) / 2, (n + 1) / 2]
    wcs.wcs.cdelt = [-0.1 / 3600, 0.1 / 3600]
    data = np.random.default_rng(0).normal(size=(n, n)).astype(np.float32)
    fits.PrimaryHDU(data, wcs.to_header()).writeto(path)


class FakeEuclidClient:
    """Stands in for astroquery's EuclidClass (cutouts, login)."""

    def __init__(self, *, cutout: str = "ok", password: str = "right") -> None:
        self.cutout_mode = cutout
        self.password = password
        self.cutout_calls: list[dict[str, Any]] = []
        self._TapPlus__isLoggedIn = False

    def get_cutout(self, **kwargs: Any) -> list[str] | None:
        self.cutout_calls.append(kwargs)
        if self.cutout_mode == "none":
            return None  # what astroquery does on errors
        if self.cutout_mode == "flaky" and len(self.cutout_calls) == 1:
            return None  # transient failure, then success
        if self.cutout_mode == "raise":
            raise ConnectionError("cutout service down")
        out = Path(kwargs["output_file"])
        coord = kwargs["coordinate"]
        first = len(self.cutout_calls) == 1
        if self.cutout_mode == "empty-then-ok" and first:
            out.write_bytes(b"")  # HTTP 200 with an empty body
            return [str(out)]
        if self.cutout_mode in ("wrong-then-ok", "always-wrong") and (
            first or self.cutout_mode == "always-wrong"
        ):
            write_cutout_fits(out, coord.ra.deg + 0.003, coord.dec.deg)  # another position
            return [str(out)]
        write_cutout_fits(out, coord.ra.deg, coord.dec.deg)
        files = [str(out)]
        if self.cutout_mode == "extra-files":
            readme = out.with_name("README.txt")
            readme.write_text("extracted from an archive")
            files.insert(0, str(readme))
        return files

    def login(self, *, user: str | None = None, password: str | None = None) -> None:
        # astroquery logs failures instead of raising
        self._TapPlus__isLoggedIn = password == self.password

    def logout(self) -> None:
        self._TapPlus__isLoggedIn = False
