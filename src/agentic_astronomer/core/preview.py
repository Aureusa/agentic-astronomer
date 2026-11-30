"""A short look at a saved table: first rows and per-column summaries."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from astropy.table import Table

from agentic_astronomer.core.errors import InvalidQueryError

MAX_PREVIEW_ROWS = 50
MAX_PREVIEW_COLUMNS = 30


def _short(value: Any) -> Any:
    if value is np.ma.masked:
        return None
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        return round(value, 6) if np.isfinite(value) else None
    if isinstance(value, bytes):
        value = value.decode(errors="replace")
    if isinstance(value, str) and len(value) > 60:
        return value[:57] + "..."
    return value


def preview_table(
    path: str | Path, *, n_rows: int = 10, columns: list[str] | None = None
) -> dict[str, Any]:
    """First ``n_rows`` rows (at most 50) and min/median/max / missing counts per column."""
    path = Path(path).expanduser()
    if not path.is_file():
        raise InvalidQueryError(f"Table {path} not found.")
    try:
        table = Table.read(path)
    except Exception as exc:
        raise InvalidQueryError(
            f"Could not read {path} as a table ({type(exc).__name__})."
        ) from exc
    n_rows = max(1, min(int(n_rows), MAX_PREVIEW_ROWS))
    names = table.colnames
    if columns:
        missing = [c for c in columns if c not in names]
        if missing:
            raise InvalidQueryError(f"Columns {missing} not in the table. Columns: {names[:40]}")
        names = columns
    shown = names[:MAX_PREVIEW_COLUMNS]
    summaries = []
    for name in shown:
        col = table[name]
        info: dict[str, Any] = {"name": name, "dtype": str(col.dtype)}
        if col.unit is not None:
            info["unit"] = str(col.unit)
        masked = int(np.ma.count_masked(col)) if hasattr(col, "mask") else 0
        if masked:
            info["n_missing"] = masked
        if col.dtype.kind in "iuf" and len(col):
            values = np.ma.filled(np.ma.asarray(col, dtype=float), np.nan)
            finite = values[np.isfinite(values)]
            if finite.size:
                info.update(
                    min=_short(finite.min()),
                    median=_short(float(np.median(finite))),
                    max=_short(finite.max()),
                )
        summaries.append(info)
    rows = [
        {name: _short(table[name][i]) for name in shown} for i in range(min(n_rows, len(table)))
    ]
    out: dict[str, Any] = {
        "path": str(path),
        "n_rows": len(table),
        "n_columns": len(table.colnames),
        "columns": summaries,
        "rows": rows,
    }
    if len(names) > MAX_PREVIEW_COLUMNS:
        out["note"] = (
            f"Showing {MAX_PREVIEW_COLUMNS} of {len(names)} columns; pass columns=[...] to choose."
        )
    return out
