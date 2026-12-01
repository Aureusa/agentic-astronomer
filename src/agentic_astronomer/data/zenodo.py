"""Data published on Zenodo (paper catalogues, value-added products): inspect a record and
download its files through the Zenodo REST API.

A record can be given as its ID (``15106473``), DOI (``10.5281/zenodo.15106473``), or any
Zenodo / doi.org URL. Downloads are streamed, checked against the record's MD5 checksum and
size limit, stored under ``<out_dir>/data/zenodo/<record id>/``, and get a provenance
sidecar with the record's citation.
"""

from __future__ import annotations

import hashlib
import html
import re
from pathlib import Path
from typing import Any

import requests

from agentic_astronomer.core.errors import (
    ArchiveUnavailableError,
    InvalidQueryError,
    short_message,
)
from agentic_astronomer.core.output import output_dir
from agentic_astronomer.core.provenance import Provenance, write_provenance
from agentic_astronomer.core.results import DownloadResult

API = "https://zenodo.org/api/records"
DEFAULT_MAX_MB = 500.0
_ID = re.compile(r"(?:zenodo[./]|records?/|^)(\d{5,})\b", re.I)


def record_id(record: str | int) -> str:
    """'15106473', '10.5281/zenodo.15106473', 'https://zenodo.org/records/15106473' -> id."""
    text = str(record).strip()
    match = _ID.search(text)
    if not match:
        raise InvalidQueryError(
            f"Not a Zenodo record: {record!r}. Give the record ID, its DOI "
            "(10.5281/zenodo.<id>) or a zenodo.org link."
        )
    return match.group(1)


def _get_json(rid: str, session: Any = requests) -> dict[str, Any]:
    try:
        response = session.get(f"{API}/{rid}", timeout=60)
    except requests.RequestException as exc:
        raise ArchiveUnavailableError(
            f"Zenodo unreachable ({type(exc).__name__}: {short_message(exc)}). Try again later."
        ) from exc
    if response.status_code == 404:
        raise InvalidQueryError(f"Zenodo record {rid} does not exist (or is not public).")
    if response.status_code != 200:
        raise ArchiveUnavailableError(f"Zenodo returned HTTP {response.status_code} for {rid}.")
    data: dict[str, Any] = response.json()
    return data


def _citation(meta: dict[str, Any], doi: str | None) -> str:
    creators = [c.get("name", "") for c in meta.get("creators", [])]
    authors = (creators[0] + " et al.") if len(creators) > 2 else " & ".join(creators)
    year = str(meta.get("publication_date", ""))[:4]
    return f"{authors} ({year}). {meta.get('title', '')}. Zenodo. https://doi.org/{doi}"


def inspect_record(record: str | int, *, session: Any = requests) -> dict[str, Any]:
    """Title, authors, DOI, licence, citation, short description and the files (with sizes)."""
    rid = record_id(record)
    data = _get_json(rid, session)
    meta = data.get("metadata", {})
    doi = data.get("doi") or meta.get("doi")
    description = html.unescape(re.sub(r"<[^>]+>", " ", meta.get("description") or ""))
    description = re.sub(r"\s+", " ", description).strip()
    return {
        "record": rid,
        "title": meta.get("title"),
        "authors": [c.get("name") for c in meta.get("creators", [])][:10],
        "publication_date": meta.get("publication_date"),
        "doi": doi,
        "license": (meta.get("license") or {}).get("id"),
        "access": meta.get("access_right"),
        "citation": _citation(meta, doi),
        "description": description[:1500],
        "files": [
            {
                "name": f.get("key"),
                "size_mb": round((f.get("size") or 0) / 1e6, 2),
                "checksum": f.get("checksum"),
            }
            for f in data.get("files", [])
        ],
        "url": (data.get("links") or {}).get("self_html") or f"https://zenodo.org/records/{rid}",
    }


def download_record_file(
    record: str | int,
    filename: str,
    *,
    max_mb: float = DEFAULT_MAX_MB,
    out_dir: str | Path | None = None,
    session: Any = requests,
) -> DownloadResult:
    """Download one file of a record (refusing if larger than ``max_mb``)."""
    rid = record_id(record)
    data = _get_json(rid, session)
    files = {f.get("key"): f for f in data.get("files", [])}
    if filename not in files:
        raise InvalidQueryError(
            f"Record {rid} has no file {filename!r}. Files: "
            + ", ".join(f"{k} ({(v.get('size') or 0) / 1e6:.1f} MB)" for k, v in files.items())
        )
    entry = files[filename]
    size_mb = (entry.get("size") or 0) / 1e6
    if size_mb > max_mb:
        smaller = [k for k, v in files.items() if (v.get("size") or 0) / 1e6 <= max_mb]
        raise InvalidQueryError(
            f"{filename} is {size_mb:.0f} MB > max_mb={max_mb:g}. Raise max_mb, or choose a "
            f"smaller file ({', '.join(smaller) or 'none fits'})."
        )
    dest_dir = output_dir(out_dir) / "data" / "zenodo" / rid
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename
    checksum = str(entry.get("checksum") or "")
    notes: list[str] = []
    if dest.exists() and _md5_matches(dest, checksum):
        notes.append("Already downloaded (checksum matches); not fetched again.")
    else:
        url = (entry.get("links") or {}).get("self") or f"{API}/{rid}/files/{filename}/content"
        part = dest.with_name(dest.name + ".part")
        try:
            with session.get(url, stream=True, timeout=120) as response:
                response.raise_for_status()
                with open(part, "wb") as fh:
                    for chunk in response.iter_content(1 << 20):
                        fh.write(chunk)
        except requests.RequestException as exc:
            part.unlink(missing_ok=True)
            raise ArchiveUnavailableError(
                f"Download of {filename} from Zenodo failed ({type(exc).__name__}: "
                f"{short_message(exc)}). Try again later."
            ) from exc
        if not _md5_matches(part, checksum):
            part.unlink(missing_ok=True)
            raise ArchiveUnavailableError(
                f"Checksum mismatch for {filename} (expected {checksum}); download discarded."
            )
        part.replace(dest)
    meta = data.get("metadata", {})
    doi = data.get("doi")
    prov = Provenance(
        archive="zenodo",
        query={"record": rid, "file": filename},
        service_url=f"https://zenodo.org/records/{rid}",
        release=meta.get("title"),
        citation=_citation(meta, doi),
        extra={"doi": doi, "license": (meta.get("license") or {}).get("id"), "checksum": checksum},
    )
    return DownloadResult(
        files=(dest,),
        total_mb=dest.stat().st_size / 1e6,
        product_id=f"{rid}/{filename}",
        archive="zenodo",
        provenance_path=write_provenance(dest, prov),
        notes=tuple(notes),
    )


def _md5_matches(path: Path, checksum: str) -> bool:
    if not checksum.startswith("md5:"):
        return True  # nothing to compare against
    digest = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest() == checksum.split(":", 1)[1]
