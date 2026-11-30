"""Collect what to cite for a set of result files, from their provenance sidecars."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from agentic_astronomer.core.errors import InvalidQueryError
from agentic_astronomer.core.provenance import SIDECAR_SUFFIX, read_provenance, sidecar_path

MAX_FILES = 100_000


def _sidecars(paths: Iterable[str | Path]) -> list[Path]:
    found: list[Path] = []
    for raw in paths:
        path = Path(raw).expanduser()
        if path.is_dir():
            found.extend(sorted(path.rglob(f"*{SIDECAR_SUFFIX}")))
        elif path.name.endswith(SIDECAR_SUFFIX) and path.exists():
            found.append(path)
        elif sidecar_path(path).exists():
            found.append(sidecar_path(path))
        if len(found) > MAX_FILES:
            break
    return found


def collect_citations(paths: Iterable[str | Path]) -> dict[str, Any]:
    """Unique citation texts (with the archives and releases they cover) for the files or
    directories given. Files without a provenance sidecar are counted, not cited."""
    paths = list(paths)
    if not paths:
        raise InvalidQueryError("Give at least one file or directory.")
    sidecars = _sidecars(paths)
    by_text: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = defaultdict(int)
    for sc in sidecars:
        try:
            prov = read_provenance(sc)
        except Exception:
            continue
        counts[prov.archive] += 1
        text = (prov.citation or "").strip()
        if not text:
            continue
        entry = by_text.setdefault(text, {"text": text, "archives": set(), "releases": set()})
        entry["archives"].add(prov.archive)
        if prov.release:
            entry["releases"].add(prov.release)
    citations = [
        {"archives": sorted(e["archives"]), "releases": sorted(e["releases"]), "text": e["text"]}
        for e in by_text.values()
    ]
    return {
        "n_files_with_provenance": len(sidecars),
        "files_per_archive": dict(counts),
        "citations": citations,
        "acknowledgement": "\n\n".join(c["text"] for c in citations),
    }
