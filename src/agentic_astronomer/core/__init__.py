"""Core building blocks: coordinates, name resolution, cache, provenance, result types."""

from agentic_astronomer.core.auth import AuthMethod, Credentials, CredentialStore
from agentic_astronomer.core.cache import Cache, cache_key, default_cache_dir
from agentic_astronomer.core.coords import ParsedTarget, parse_coordinates, parse_target
from agentic_astronomer.core.coverage import (
    AllSky,
    Coverage,
    CoverageCheck,
    CoverageStatus,
    DecRange,
    MOCCoverage,
    PointedCoverage,
)
from agentic_astronomer.core.errors import (
    AgenticAstronomerError,
    ArchiveUnavailableError,
    CapabilityNotSupportedError,
    InvalidCoordinateError,
    NameResolutionError,
    UnknownArchiveError,
)
from agentic_astronomer.core.provenance import (
    Provenance,
    read_provenance,
    sidecar_path,
    write_provenance,
)
from agentic_astronomer.core.resolve import ResolvedObject, resolve_name
from agentic_astronomer.core.results import DownloadResult, ImageResult, TableResult, image_stats

__all__ = [
    "AgenticAstronomerError",
    "AllSky",
    "ArchiveUnavailableError",
    "AuthMethod",
    "Cache",
    "CapabilityNotSupportedError",
    "Coverage",
    "CoverageCheck",
    "CoverageStatus",
    "CredentialStore",
    "Credentials",
    "DecRange",
    "DownloadResult",
    "ImageResult",
    "InvalidCoordinateError",
    "MOCCoverage",
    "NameResolutionError",
    "ParsedTarget",
    "PointedCoverage",
    "Provenance",
    "ResolvedObject",
    "TableResult",
    "UnknownArchiveError",
    "cache_key",
    "default_cache_dir",
    "image_stats",
    "parse_coordinates",
    "parse_target",
    "read_provenance",
    "resolve_name",
    "sidecar_path",
    "write_provenance",
]
