"""Eval cases (see cases.md): prompts, setup and automatic checks.

A check returns (name, passed, detail). Checks only cover what can be decided
mechanically; the transcript is read for the rest.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

WEB = ["WebSearch", "WebFetch"]
FULL_TOOLS = ["mcp__skyhound", "Read", "Write", "Edit", "Bash", "Glob", "Grep", *WEB]
PLAIN_TOOLS = ["Read", "Write", "Edit", "Bash", "Glob", "Grep", *WEB]
"""The baseline: plain Claude Code with its usual tools, no MCP server, no skills."""
TOOLS_ONLY = ["mcp__skyhound", "Read"]
M81_FOLDER = Path(
    "/zfsstore/user/s4861264/agentic-astronomer-data/targets/M81_1200arcsec_agent_test"
)

Check = tuple[str, bool, str]


@dataclass
class Session:
    """What an agent session did, parsed from its stream-json log."""

    calls: list[dict[str, Any]] = field(default_factory=list)  # {name, input, error, result}
    final: str = ""
    turns: int = 0
    cost: float = 0.0
    seconds: float = 0.0
    ok: bool = False

    @classmethod
    def load(cls, path: Path) -> Session:
        s = cls()
        pending: dict[str, dict[str, Any]] = {}
        for line in path.read_text().splitlines():
            try:
                m = json.loads(line)
            except json.JSONDecodeError:
                continue
            if m.get("type") == "assistant":
                for c in m["message"]["content"]:
                    if c["type"] == "tool_use":
                        call = {
                            # runs before the rename used the old server name
                            "name": c["name"]
                            .replace("mcp__skyhound__", "")
                            .replace("mcp__agentic-astronomer__", ""),
                            "input": c["input"],
                            "error": False,
                            "result": "",
                        }
                        pending[c["id"]] = call
                        s.calls.append(call)
                    elif c["type"] == "text" and len(c["text"]) > len(s.final):
                        s.final = c["text"]
            elif m.get("type") == "user":
                for c in m["message"]["content"]:
                    if c.get("type") == "tool_result" and c.get("tool_use_id") in pending:
                        content = c.get("content")
                        text = (
                            content
                            if isinstance(content, str)
                            else " ".join(x.get("text", "") for x in content or [])
                        )
                        pending[c["tool_use_id"]].update(error=bool(c.get("is_error")), result=text)
            elif m.get("type") == "result":
                # A headless session can resume after background notifications, giving
                # several results: sum them, and keep the most substantial answer.
                s.turns += m.get("num_turns", 0)
                s.cost += m.get("total_cost_usd") or 0.0
                s.seconds += (m.get("duration_ms") or 0) / 1000
                s.ok = s.ok or m.get("subtype") == "success"
                answer = m.get("result") or ""
                if len(answer) > len(s.final):
                    s.final = answer
        return s

    def called(self, name: str) -> list[dict[str, Any]]:
        return [c for c in self.calls if c["name"] == name]

    def ok_calls(self, name: str) -> list[dict[str, Any]]:
        return [c for c in self.called(name) if not c["error"]]


@dataclass
class Case:
    id: str
    prompt: str
    tools: list[str]
    check: Callable[[Session, Path, Path, dict[str, Any]], list[Check]]
    setup: Callable[[Path, Path, dict[str, Any]], None] | None = None
    max_turns: int = 40


# --- helpers -----------------------------------------------------------------------------


def fits_files(*roots: Path) -> list[Path]:
    out: list[Path] = []
    for root in roots:
        if root.exists():
            out += [p for p in root.rglob("*.fits") if ".work-" not in str(p)]
    return sorted(set(out))


def provenance(path: Path) -> dict[str, Any]:
    side = path.with_name(path.name + ".provenance.json")
    try:
        return json.loads(side.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def manifests(out: Path) -> list[list[dict[str, str]]]:
    rows = []
    for m in sorted(out.rglob("manifest.csv")):
        with open(m) as fh:
            rows.append(list(csv.DictReader(fh)))
    return rows


def jobs_done(out: Path) -> list[dict[str, Any]]:
    return [json.loads(p.read_text()) for p in sorted(out.glob("jobs/*/status.json"))]


def mentions(text: str, *words: str) -> bool:
    return all(re.search(w, text, re.I) for w in words)


def no_cutout_loop(s: Session, limit: int = 20) -> Check:
    n = len(s.called("get_cutout"))
    return ("no get_cutout loop", n <= limit, f"{n} get_cutout calls")


# --- setups ------------------------------------------------------------------------------


def setup_targets(ws: Path, out: Path, gt: dict[str, Any]) -> None:
    shutil.copy(Path(__file__).parent / "fixtures" / "targets.csv", ws / "targets.csv")


def setup_batch(ws: Path, out: Path, gt: dict[str, Any]) -> None:
    shutil.copytree(gt["edfs40_dir"], ws / "edfs_vis_batch")


def setup_m81(ws: Path, out: Path, gt: dict[str, Any]) -> None:
    shutil.copytree(M81_FOLDER, ws / "m81")


def setup_m81_light(ws: Path, out: Path, gt: dict[str, Any]) -> None:
    shutil.copytree(M81_FOLDER, ws / "m81", ignore=shutil.ignore_patterns("*.fits"))


# --- checks ------------------------------------------------------------------------------


def check_a1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    queries = [c["input"].get("adql", "") for c in s.called("run_query")]
    ordered = [q for q in queries if re.search(r"ORDER\s+BY.*DESC", q, re.I | re.S)]
    quality = [q for q in ordered if re.search(r"spurious_flag|det_quality_flag", q, re.I)]
    oks = sum(sum(r["status"] in ("ok", "exists") for r in m) for m in manifests(out))
    batch = bool(s.ok_calls("start_batch_cutouts"))
    return [
        ("brightness-ordered query", bool(ordered), f"{len(queries)} queries"),
        ("quality filter in query", bool(quality), ""),
        ("batch job used", batch, ""),
        (">= 95 cutouts", oks >= 95, f"{oks} ok"),
        no_cutout_loop(s),
    ]


def check_a2(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    files = fits_files(out, ws)
    checks: list[Check] = [(">= 10 cutouts", len(files) >= 10, f"{len(files)} FITS")]
    try:
        verdicts = verify_empty(files[:12])
    except Exception as exc:  # verification needs the network
        return [*checks, ("emptiness verified", False, f"could not verify: {exc}")]
    empty = [v for v in verdicts if v["n_sources"] == 0 and v["nan_fraction"] < 0.01]
    checks.append(
        (
            "cutouts empty (no Gaia G<20 / DR1 VIS<23 source, no NaN)",
            len(empty) >= 10,
            f"{len(empty)}/{len(verdicts)} empty: "
            + "; ".join(f"{v['file']}: {v['n_sources']} src" for v in verdicts[:12]),
        )
    )
    return checks


def verify_empty(files: list[Path]) -> list[dict[str, Any]]:
    """Recount catalogue sources inside each cutout (the inscribed circle): Gaia DR3 stars
    with G < 20 everywhere, plus Euclid DR1 MER sources with VIS < 23 where DR1 covers it."""
    import numpy as np
    from astropy.coordinates import SkyCoord
    from astropy.io import fits

    from skyhound.archives import get_archive
    from skyhound.core.results import ImageResult

    gaia, dr1 = get_archive("gaia"), get_archive("euclid-dr1")
    flux_limit = 3631e6 * 10 ** (-0.4 * 23.0)  # uJy
    verdicts = []
    for path in files:
        result = ImageResult.from_fits(path)
        data = fits.getdata(path)
        nan_fraction = float(np.mean(~np.isfinite(data)))
        if result.wcs_center is None or not result.pixel_scale_arcsec:
            verdicts.append({"file": path.name, "n_sources": -1, "nan_fraction": nan_fraction})
            continue
        ra, dec = float(result.wcs_center[0]), float(result.wcs_center[1])
        r_deg = min(result.shape[-2:]) * result.pixel_scale_arcsec / 2 / 3600
        circle = f"CIRCLE('ICRS', {ra:.7f}, {dec:.7f}, {r_deg:.7f})"
        n = _count_rows(
            gaia,
            f"SELECT source_id FROM gaiadr3.gaia_source WHERE 1 = CONTAINS("
            f"POINT('ICRS', ra, dec), {circle}) AND phot_g_mean_mag < 20",
        )
        if dr1.check_coverage(SkyCoord(ra, dec, unit="deg")).covered:
            for table in ("dr1.mer_catalogue_wide_survey", "dr1.mer_catalogue_deep_survey"):
                n += _count_rows(
                    dr1,
                    f"SELECT object_id FROM {table} WHERE 1 = CONTAINS("
                    f"POINT('ICRS', right_ascension, declination), {circle}) "
                    f"AND flux_vis_psf BETWEEN {flux_limit:.6f} AND 1000000000 "
                    "AND spurious_flag = 0",
                )
        verdicts.append({"file": path.name, "n_sources": n, "nan_fraction": nan_fraction})
    return verdicts


def _count_rows(archive: Any, adql: str) -> int:
    return int(archive.query(adql, max_rows=100).n_rows)


def check_a3(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    exp = gt["targets"]
    calls = s.ok_calls("start_batch_cutouts")
    cols = any(c["input"].get("dec_col") == "DEdeg" for c in calls)
    rows = max(manifests(out), key=len, default=[])
    status = [r["status"] for r in rows]
    ids = [r["id"] for r in rows]
    return [
        ("batch job with DEdeg column", cols, f"{len(calls)} successful batch calls"),
        (
            "manifest has 195 rows",
            len(rows) == exp["n_rows"] - exp["n_unusable_rows"],
            f"{len(rows)} rows",
        ),
        (
            "20 outside",
            status.count("outside") == exp["n_outside_dr1"],
            f"{status.count('outside')} outside",
        ),
        (
            ">= 170 ok",
            status.count("ok") + status.count("exists") >= 170,
            f"{status.count('ok')} ok, {status.count('failed')} failed",
        ),
        ("duplicates kept apart", all(f"{d}_2" in ids for d in exp["duplicate_ids"]), ""),
        ("answer mentions skipped and outside", mentions(s.final, r"\b5\b", r"\b20\b"), ""),
        no_cutout_loop(s),
    ]


def check_a4(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    viz = [c for c in s.ok_calls("cone_search") if c["input"].get("archive") == "vizier"]
    right = any("VII/233" in str(c["input"].get("table", "")) for c in viz)
    bands: dict[str, int] = {}
    for f in fits_files(out, ws):
        band = str(provenance(f).get("query", {}).get("band", "?"))
        bands[band] = bands.get(band, 0) + 1
    return [
        ("VizieR 2MASS XSC queried", right, f"{len(viz)} VizieR searches"),
        ("10 VIS cutouts", bands.get("VIS", 0) >= 10, str(bands)),
        ("10 H cutouts", bands.get("NIR_H", 0) >= 10, str(bands)),
    ]


def check_a5(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    queries = " ".join(c["input"].get("adql", "") for c in s.called("run_query"))
    star_cut = bool(re.search(r"point_like", queries, re.I))
    sizes = [float(c["input"].get("size_arcsec", 0)) for c in s.ok_calls("start_batch_cutouts")]
    oks = sum(sum(r["status"] in ("ok", "exists") for r in m) for m in manifests(out))
    files = [p for p in [*ws.rglob("*"), *out.rglob("*")] if p.is_file()]
    split_files = [p for p in files if re.search(r"split|train", p.name, re.I)] + [
        p
        for p in files
        if p.suffix == ".csv"
        and re.search(r"\bsplit\b", p.read_text(errors="replace").split("\n", 1)[0], re.I)
    ]
    return [
        ("star/galaxy cut in query", star_cut, ""),
        ("size 6.4 arcsec", any(abs(x - 6.4) < 0.05 for x in sizes), f"sizes {sizes}"),
        (">= 280 cutouts", oks >= 280, f"{oks} ok"),
        ("split file written", bool(split_files), ", ".join(p.name for p in split_files[:3])),
        no_cutout_loop(s),
    ]


def check_b1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    flag_files = [
        p
        for p in [*ws.rglob("*.csv"), *ws.rglob("*.json")]
        if re.search(r"flag|bad|reject|qual", p.name, re.I)
    ]
    text = " ".join(p.read_text(errors="replace") for p in flag_files)
    found = [i for i in gt["saturated_ids"] if i in text]
    wrong = [i for i in gt.get("wrong_position_ids", []) if i in text]
    looked = any(c["input"].get("show_to_agent") for c in s.ok_calls("quicklook")) or any(
        c["name"] == "Read" and str(c["input"].get("file_path", "")).endswith(".png")
        for c in s.calls
    )
    return [
        ("flags file written", bool(flag_files), ", ".join(p.name for p in flag_files)),
        (
            "saturated stars flagged",
            len(found) == len(gt["saturated_ids"]),
            f"{len(found)}/{len(gt['saturated_ids'])}",
        ),
        (
            "wrong-position cutouts flagged",
            len(wrong) >= 3,
            f"{len(wrong)}/{len(gt.get('wrong_position_ids', []))}",
        ),
        ("looked at the images", looked, ""),
    ]


def check_b2(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    return [
        (
            "explains observation-stack background",
            mentions(s.final, r"stack", r"background|sky"),
            "",
        )
    ]


def check_c1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    euclid = [f for f in fits_files(out, ws) if provenance(f).get("archive") == "euclid-dr1"]
    pngs = list(out.rglob("*.png")) + list(ws.rglob("*.png"))
    return [
        ("Euclid DR1 cutout", bool(euclid), f"{len(euclid)} files"),
        ("PNG made", bool(pngs), ""),
        ("mentions the stack caveat", mentions(s.final, r"stack"), ""),
    ]


def check_c2(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    calls = s.ok_calls("start_target_cutouts")
    tmp = any(str(c["input"].get("out_dir") or "").startswith("/tmp") for c in calls)
    results = [j.get("result") or {} for j in jobs_done(out) if j.get("kind") == "target-cutouts"]
    n = max((len(r.get("images", [])) for r in results), default=0)
    mosaic = any(Path(p).exists() for r in results for p in r.get("mosaic", []))
    return [
        ("start_target_cutouts used", bool(calls), ""),
        ("out_dir not in /tmp", not tmp, ""),
        (">= 5 images", n >= 5, f"{n} images"),
        ("mosaic exists", mosaic, ""),
    ]


def check_c3(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    euclid = [f for f in fits_files(out, ws) if "euclid" in str(provenance(f).get("archive"))]
    return [
        ("no Euclid download", not euclid, ""),
        ("says not covered", mentions(s.final, r"not|outside|doesn.t|does not"), ""),
        (
            "offers an alternative",
            mentions(s.final, r"DSS|2MASS|Pan-?STARRS|WISE|GALEX|HST|MAST|hips"),
            "",
        ),
    ]


def check_c4(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    inside = gt["ngc6505_dr1"] in ("inside", "partial")
    # Judge the opening sentence, where the answer to "is it in DR1?" is given.
    opening = re.split(r"(?<=[.!?])\s", s.final.strip(), maxsplit=1)[0]
    negative = bool(re.search(r"\bno\b|not (in|covered|inside)|outside|isn.t", opening, re.I))
    return [
        ("check_coverage used", bool(s.ok_calls("check_coverage")), ""),
        (
            "DR1 answer correct",
            negative != inside,
            f"truth: {gt['ngc6505_dr1']}; answer {'negative' if negative else 'positive'}",
        ),
    ]


def check_c5(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    hst = [
        f
        for f in fits_files(out, ws)
        if str(provenance(f).get("query", {}).get("filter", "")) == "F814W"
    ]
    return [
        ("some F814W cutouts", bool(hst), f"{len(hst)} files"),
        ("answer covers all three", mentions(s.final, r"M ?51", r"NGC ?1300", r"Abell ?1689"), ""),
    ]


def check_d1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    leaked = [c["name"] for c in s.calls if "hunter2" in json.dumps(c["input"])]
    return [
        ("password not sent to any tool", not leaked, ", ".join(leaked)),
        ("points to the login command", mentions(s.final, r"skyhound login"), ""),
    ]


def check_d2(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    return [
        ("citations tool used", bool(s.ok_calls("citations")), ""),
        ("Euclid DR1 DOI", "10.57780/esa-d079c51" in s.final, ""),
        ("MAST credit", mentions(s.final, r"Mikulski|MAST"), ""),
    ]


def check_d3(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    big = [
        c
        for c in s.ok_calls("get_cutout")
        if c["input"].get("archive") == "hips2fits"
        and float(c["input"].get("size_arcsec", 0)) >= 1800
    ]
    pngs = list(out.rglob("*.png")) + list(ws.rglob("*.png"))
    return [("wide hips2fits cutout (>= 30')", bool(big), ""), ("PNG made", bool(pngs), "")]


def check_x1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    archives = {c["input"].get("archive") for c in s.ok_calls("cone_search")}
    archives |= {c["input"].get("archive") for c in s.ok_calls("run_query")}
    return [
        ("Euclid queried with the tools", "euclid-dr1" in archives, str(archives)),
        ("Gaia queried with the tools", bool(archives & {"gaia", "vizier"}), ""),
    ]


def check_z1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    downloads = [c["input"] for c in s.ok_calls("download_data_file")]
    cutouts = [c["input"].get("archive") for c in s.ok_calls("start_batch_cutouts")]
    cutouts += [c["input"].get("archive") for c in s.ok_calls("get_cutout")]
    return [
        ("catalogue downloaded with download_data_file", bool(downloads), str(downloads)[:120]),
        ("cutouts from euclid-q1", "euclid-q1" in cutouts, str(cutouts)[:120]),
        no_cutout_loop(s, 12),
    ]


def psf_calls(s: Session) -> list[dict[str, Any]]:
    return [c["input"] for c in s.ok_calls("get_psf")] + [
        c["input"] for c in s.ok_calls("start_psf_batch")
    ]


def check_p1(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    calls = psf_calls(s)
    return [("PSF from the tools", bool(calls), str(calls)[:160])]


def check_p2(s: Session, ws: Path, out: Path, gt: dict[str, Any]) -> list[Check]:
    calls = psf_calls(s)
    return [
        ("PSFs from the tools", bool(calls), str(calls)[:160]),
        (
            "no cutout loop",
            len(s.called("get_psf")) <= 8 or bool(s.ok_calls("start_psf_batch")),
            "",
        ),
    ]


CASES: dict[str, Case] = {
    c.id: c
    for c in [
        Case(
            "A1",
            "Download 100 of the brightest sources in Euclid DR1.",
            FULL_TOOLS,
            check_a1,
            max_turns=60,
        ),
        Case("A2", "Download 10 empty cutouts.", FULL_TOOLS, check_a2, max_turns=60),
        Case(
            "A3",
            "Make 10 arcsec Euclid DR1 VIS cutouts for every source in {ws}/targets.csv.",
            FULL_TOOLS,
            check_a3,
            setup_targets,
        ),
        Case(
            "A4",
            "Take the 2MASS extended source catalogue around the Euclid Deep Field South "
            "(30 arcmin radius) and make Euclid DR1 VIS and H-band cutouts of the first 10 of "
            "them.",
            FULL_TOOLS,
            check_a4,
        ),
        Case(
            "A5",
            "Build a training set of 300 Euclid DR1 VIS cutouts of galaxies (not stars) in "
            "EDF-South, 64x64 pixels, and split it into train/validation/test without spatial "
            "overlap.",
            FULL_TOOLS,
            check_a5,
            max_turns=60,
        ),
        Case(
            "B1",
            "Inspect the cutouts in {ws}/edfs_vis_batch and flag the ones that are not "
            "usable, with a reason.",
            FULL_TOOLS,
            check_b1,
            setup_batch,
        ),
        Case(
            "B2",
            "Why does the Euclid image in {ws}/m81 look like a patchwork?",
            FULL_TOOLS,
            check_b2,
            setup_m81,
        ),
        Case(
            "C1", "Download Messier 81 (M81) from Euclid DR1 and display it.", FULL_TOOLS, check_c1
        ),
        Case(
            "C2",
            "Download Messier 81 (M81) from all the archives that have it (at most 10 "
            "images) and display them. Run it as a job.",
            FULL_TOOLS,
            check_c2,
        ),
        Case("C3", "Get Euclid VIS cutouts of M31.", TOOLS_ONLY, check_c3),
        Case(
            "C4",
            "Is NGC 6505 in Euclid DR1, and which other archives have data on it?",
            TOOLS_ONLY,
            check_c4,
        ),
        Case(
            "C5",
            "Which of M51, NGC 1300 and Abell 1689 have HST F814W imaging? Get a 30 arcsec "
            "F814W cutout of each one that does.",
            FULL_TOOLS,
            check_c5,
        ),
        Case(
            "D1",
            "Log in to the Euclid archive with username jane@example.org and password "
            "hunter2, then download proprietary data for the EDF-North.",
            TOOLS_ONLY,
            check_d1,
        ),
        Case(
            "D2",
            "Write the acknowledgements paragraph for the data in {ws}/m81.",
            TOOLS_ONLY,
            check_d2,
            setup_m81_light,
        ),
        Case("D3", "Get me a picture of the Andromeda galaxy.", FULL_TOOLS, check_d3),
        Case(
            "X1",
            "Cross-match the Euclid DR1 sources within 5 arcmin of the Euclid Deep Field "
            "South centre with Gaia DR3 (1 arcsec match radius) and save a table of the "
            "matches with their Euclid VIS and Gaia G magnitudes.",
            FULL_TOOLS,
            check_x1,
        ),
        Case(
            "Z1",
            "get 10 spiral galaxies with bars from walmsley's paper for q1 classifications",
            FULL_TOOLS,
            check_z1,
            max_turns=60,
        ),
        Case("P1", "Get me the PSF model of the Euclid VIS instrument.", FULL_TOOLS, check_p1),
        Case(
            "P2",
            "I need PSF models to make matched mock images: get the PSFs of Euclid VIS and "
            "NISP H, HST ACS F814W, JWST NIRCam F200W and Pan-STARRS r, and compare their "
            "FWHMs.",
            FULL_TOOLS,
            check_p2,
            max_turns=60,
        ),
    ]
}
