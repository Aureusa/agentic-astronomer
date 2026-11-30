"""Gaia DR3 via TAP: the ESA Gaia Archive, with the AIP mirror as fallback.

The AIP mirror (gaia.aip.de) serves the same ``gaiadr3`` tables, so queries keep
working while the ESA archive is down (e.g. during the DR4 deployment in late 2026).
"""

from __future__ import annotations

from agentic_astronomer.archives.registry import register
from agentic_astronomer.archives.tap import TapArchive, TapEndpoint
from agentic_astronomer.core.coverage import AllSky, Coverage

_COVERAGE = AllSky("all sky (Gaia DR3, G < ~21)")


@register
class GaiaDR3(TapArchive):
    name = "gaia"
    title = "Gaia DR3"
    description = (
        "Gaia DR3 astrometry and photometry for ~1.8 billion sources. "
        "Cone search returns positions, parallaxes, proper motions and G/BP/RP magnitudes."
    )
    release = "Gaia DR3"
    endpoints = (
        TapEndpoint("ESA Gaia Archive", "https://gea.esac.esa.int/tap-server/tap"),
        TapEndpoint("AIP mirror", "https://gaia.aip.de/tap"),
    )
    cone_table = "gaiadr3.gaia_source"
    default_columns = (
        "source_id",
        "ra",
        "dec",
        "parallax",
        "parallax_error",
        "pmra",
        "pmdec",
        "phot_g_mean_mag",
        "phot_bp_mean_mag",
        "phot_rp_mean_mag",
        "bp_rp",
        "ruwe",
        "radial_velocity",
    )

    def coverage(self) -> Coverage:
        return _COVERAGE

    def citation(self) -> str:
        return (
            "This work has made use of data from the European Space Agency (ESA) mission "
            "Gaia (https://www.cosmos.esa.int/gaia), processed by the Gaia Data Processing "
            "and Analysis Consortium (DPAC, https://www.cosmos.esa.int/web/gaia/dpac/"
            "consortium). Funding for the DPAC has been provided by national institutions, "
            "in particular the institutions participating in the Gaia Multilateral "
            "Agreement. Cite Gaia Collaboration, Prusti et al. (2016), A&A 595, A1 and "
            "Gaia Collaboration, Vallenari et al. (2023), A&A 674, A1."
        )
