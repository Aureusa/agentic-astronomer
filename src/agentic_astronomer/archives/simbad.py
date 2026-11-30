"""SIMBAD objects around a position, and ADQL on SIMBAD's TAP service.

Name resolution (``resolve_object``) lives in ``core.resolve``; this archive answers
"which known objects are here?" Endpoints: CDS Strasbourg, then the Harvard mirror
(the two servers astroquery.simbad knows).
"""

from __future__ import annotations

from agentic_astronomer.archives.registry import register
from agentic_astronomer.archives.tap import TapArchive, TapEndpoint
from agentic_astronomer.core.coverage import AllSky, Coverage

_COVERAGE = AllSky("all sky")


@register
class Simbad(TapArchive):
    name = "simbad"
    title = "SIMBAD (CDS)"
    description = (
        "Known astronomical objects (stars, galaxies, ...) around a position: identifiers, "
        "object types, spectral types, redshifts, sizes. ADQL on tables such as basic, "
        "ident, otypes and flux."
    )
    release = "SIMBAD"
    endpoints = (
        TapEndpoint("CDS", "https://simbad.cds.unistra.fr/simbad/sim-tap"),
        TapEndpoint("Harvard mirror", "https://simbad.harvard.edu/simbad/sim-tap"),
    )
    cone_table = "basic"
    default_columns = (
        "main_id",
        "ra",
        "dec",
        "otype",
        "sp_type",
        "rvz_redshift",
        "rvz_radvel",
        "plx_value",
        "pmra",
        "pmdec",
        "galdim_majaxis",
        "galdim_minaxis",
    )

    def coverage(self) -> Coverage:
        return _COVERAGE

    def citation(self) -> str:
        return (
            "This research has made use of the SIMBAD database, operated at CDS, Strasbourg, "
            "France (Wenger et al. 2000, A&AS 143, 9)."
        )
