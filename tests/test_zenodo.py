"""Zenodo records and downloads with a fake HTTP session (no network)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from agentic_astronomer.core.errors import ArchiveUnavailableError, InvalidQueryError
from agentic_astronomer.core.provenance import read_provenance
from agentic_astronomer.data.zenodo import download_record_file, inspect_record, record_id

CONTENT = b"object_id,right_ascension,declination\n1,61.2,-48.4\n"
GOOD_MD5 = "md5:" + hashlib.md5(CONTENT).hexdigest()


def record_json(checksum: str = GOOD_MD5, size: int = len(CONTENT)) -> dict[str, Any]:
    return {
        "doi": "10.5281/zenodo.15106473",
        "links": {"self_html": "https://zenodo.org/records/15106473"},
        "metadata": {
            "title": "Euclid Quick Data Release (Q1): First visual morphology catalogue",
            "creators": [
                {"name": "Walmsley, Mike"},
                {"name": "Huertas-Company, Marc"},
                {"name": "Quilley, Louis"},
            ],
            "publication_date": "2025-03-19",
            "license": {"id": "cc-by-4.0"},
            "access_right": "open",
            "description": "<p>Catalogue (<code>morphology_catalog.parquet</code>)</p>",
        },
        "files": [
            {
                "key": "morphology_catalogue.csv",
                "size": size,
                "checksum": checksum,
                "links": {"self": "https://zenodo.org/files/csv"},
            },
            {"key": "cutouts.tar", "size": 3_818_000_000, "checksum": "md5:0"},
        ],
    }


class Response:
    def __init__(self, status: int, payload: Any = None, content: bytes = b"") -> None:
        self.status_code = status
        self._payload = payload
        self._content = content

    def json(self) -> Any:
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            import requests

            raise requests.HTTPError(f"HTTP {self.status_code}")

    def iter_content(self, size: int) -> list[bytes]:
        return [self._content]

    def __enter__(self) -> Response:
        return self

    def __exit__(self, *args: Any) -> None:
        return None


class Session:
    def __init__(self, record: dict[str, Any] | None, content: bytes = CONTENT) -> None:
        self.record = record
        self.content = content
        self.downloads = 0

    def get(self, url: str, **kwargs: Any) -> Response:
        if kwargs.get("stream"):
            self.downloads += 1
            return Response(200, content=self.content)
        if self.record is None:
            return Response(404)
        return Response(200, payload=self.record)


@pytest.mark.parametrize(
    "text",
    [
        "15106473",
        "10.5281/zenodo.15106473",
        "https://zenodo.org/records/15106473",
        "https://doi.org/10.5281/zenodo.15106473",
        "https://zenodo.org/record/15106473#files",
    ],
)
def test_record_id(text: str) -> None:
    assert record_id(text) == "15106473"


def test_record_id_rejects_other_things() -> None:
    with pytest.raises(InvalidQueryError, match="Not a Zenodo record"):
        record_id("arXiv:2503.15310")


def test_inspect_record() -> None:
    info = inspect_record("10.5281/zenodo.15106473", session=Session(record_json()))
    assert info["title"].startswith("Euclid Quick Data Release")
    assert info["citation"] == (
        "Walmsley, Mike et al. (2025). Euclid Quick Data Release (Q1): "
        "First visual morphology catalogue. Zenodo. "
        "https://doi.org/10.5281/zenodo.15106473"
    )
    assert info["files"][1] == {"name": "cutouts.tar", "size_mb": 3818.0, "checksum": "md5:0"}
    assert "<p>" not in info["description"]
    with pytest.raises(InvalidQueryError, match="does not exist"):
        inspect_record("123456", session=Session(None))


def test_download_verifies_and_records_provenance(tmp_path: Path) -> None:
    session = Session(record_json())
    result = download_record_file(
        "15106473", "morphology_catalogue.csv", out_dir=tmp_path, session=session
    )
    assert result.path == tmp_path / "data" / "zenodo" / "15106473" / "morphology_catalogue.csv"
    assert result.path.read_bytes() == CONTENT
    prov = read_provenance(result.path)
    assert prov.archive == "zenodo"
    assert "Walmsley" in str(prov.citation)
    again = download_record_file(
        "15106473", "morphology_catalogue.csv", out_dir=tmp_path, session=session
    )
    assert session.downloads == 1
    assert "Already downloaded" in again.notes[0]


def test_download_errors(tmp_path: Path) -> None:
    with pytest.raises(InvalidQueryError, match="3818 MB > max_mb=500"):
        download_record_file(
            "15106473", "cutouts.tar", out_dir=tmp_path, session=Session(record_json())
        )
    with pytest.raises(InvalidQueryError, match=r"has no file .nope\.csv."):
        download_record_file(
            "15106473", "nope.csv", out_dir=tmp_path, session=Session(record_json())
        )
    corrupt = Session(record_json(), content=b"truncated")
    with pytest.raises(ArchiveUnavailableError, match="Checksum mismatch"):
        download_record_file(
            "15106473", "morphology_catalogue.csv", out_dir=tmp_path, session=corrupt
        )
    assert not list((tmp_path / "data" / "zenodo" / "15106473").glob("*"))
