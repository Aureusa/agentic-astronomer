"""Core building blocks: coordinates, name resolution, cache, provenance, result types."""

from skyhound.core.auth import AuthMethod, Credentials, CredentialStore
from skyhound.core.cache import Cache, cache_key, default_cache_dir
from skyhound.core.coords import ParsedTarget, parse_coordinates, parse_target
from skyhound.core.coverage import (
    AllSky,
    Coverage,
    CoverageCheck,
    CoverageStatus,
    DecRange,
    MOCCoverage,
    PointedCoverage,
)
from skyhound.core.errors import (
    AgenticAstronomerError,
    ArchiveUnavailableError,
    CapabilityNotSupportedError,
    InvalidCoordinateError,
    NameResolutionError,
    UnknownArchiveError,
)
from skyhound.core.provenance import (
    Provenance,
    read_provenance,
    sidecar_path,
    write_provenance,
)
from skyhound.core.resolve import ResolvedObject, resolve_name
from skyhound.core.results import DownloadResult, ImageResult, TableResult, image_stats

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
