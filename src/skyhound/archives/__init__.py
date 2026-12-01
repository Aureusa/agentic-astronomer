"""Archive backends: one module per archive, all implementing ``archives.base.Archive``."""

from skyhound.archives.base import Archive, ArchiveStatus, Capability
from skyhound.archives.registry import (
    archive_names,
    check_coverage_all,
    get_archive,
    list_archives,
    register,
)

__all__ = [
    "Archive",
    "ArchiveStatus",
    "Capability",
    "archive_names",
    "check_coverage_all",
    "get_archive",
    "list_archives",
    "register",
]
