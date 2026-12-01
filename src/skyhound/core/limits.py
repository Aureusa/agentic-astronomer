"""Default caps. Every query and download is bounded; truncation is always reported."""

from __future__ import annotations

DEFAULT_MAX_ROWS = 500
"""Default row limit for catalogue queries."""

DEFAULT_MAX_CUTOUT_ARCSEC = 600.0
"""Default maximum cutout side length (10 arcmin)."""

DEFAULT_MAX_DOWNLOAD_MB = 500.0
"""Default maximum size of a single product download."""

MAX_COLUMNS_IN_SUMMARY = 30
"""Column names listed in a table summary before the rest are elided."""
