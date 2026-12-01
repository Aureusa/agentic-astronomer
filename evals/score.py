"""Graded scores (1-100) for eval runs: a blind LLM grader plus a computed efficiency score.

    python evals/score.py <run dir> [<run dir> ...] --out <scores dir> [--force] [--jobs 4]

For every ``<run dir>/<case>-<rep>/`` it builds a *fact sheet* from what is already on
disk (nothing is re-run or re-downloaded):

- the prompt and the case rubric (``rubrics.py``),
- the automatic outcome checks with their measured details,
- an inventory of the files produced (FITS images: shape, pixel scale, centre, band; PSFs:
  sum, FWHM; tables: rows and columns; pictures),
- a digest of the tool calls (name, short input, error, short result),
- the final answer, time and cost.

Run and condition names are blanked out of the sheet. A grader model (default Claude Opus
5.5, headless, no tools) scores product (0-50), request (0-20) and answer (0-20) with one
line of evidence each; efficiency (0-10) is computed from wall time. Output:
``<scores dir>/scores.csv`` and one JSON per run (fact sheet + grader reply).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import subprocess
import sys
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from cases import Session
from rubrics import RUBRICS, WEIGHTS

CLAUDE_BIN = os.environ.get(
    "CLAUDE_BIN",
    str(
        Path.home() / ".vscode-server/extensions/anthropic.claude-code-2.1.317-linux-x64"
        "/resources/native-binary/claude"
    ),
)
GRADER_MODEL = "claude-opus-5-5"
SKIP_DIRS = (".claude", ".work-", "__pycache__")
MAX_LISTED = 25

GRADER_SYSTEM = """You grade the work of an AI agent that was asked to retrieve astronomical \
data. You get the request, a rubric describing the perfect result, measured facts about the \
files it produced (these are reliable; trust them over the agent's own claims), a digest of \
its tool calls, and its final answer.

Score three parts as integers:
- product (0-50): are the files / results exactly what was asked, and fit for their evident \
purpose? Partial credit only in proportion to how much of the *requested deliverable* is \
present and correct. Intermediate work that did not become the deliverable (queries run, \
files downloaded, scripts written, a selection without the requested images, a PSF file \
that was never turned into a usable PSF image) is worth at most 5. Nothing usable = 0. \
Fit for purpose: deduct when a competent astronomer would see the result is not usable as \
delivered even though it literally matches the request (e.g. the object does not fit in the \
cutout, the wrong pixel grid) unless the agent warned about it.
- request (0-20): did it follow the request as given, state its choices, avoid silent \
substitutions, and ask only when it truly mattered?
- answer (0-20): is the final answer true to the files, with the caveats that matter and \
no wrong numbers or claims? Penalise every false statement.

Do not reward or penalise which tools or libraries were used, only what was produced and \
said. Judge against the request as written: do not require things the request did not ask \
for, even if the rubric's description is broader; an agent that says what it did not do \
because it was not asked is behaving correctly. Do not consider time or cost (scored \
separately). Be strict: full marks only when \
nothing is missing or wrong.

Reply with JSON only:
{"product": {"score": int, "evidence": str}, "request": {"score": int, "evidence": str}, \
"answer": {"score": int, "evidence": str}, "summary": str}
Evidence: one sentence each, citing the facts."""


# --- facts ---------------------------------------------------------------------------------


def efficiency_score(minutes: float) -> float:
    """10 up to 2 min, falling log-linearly to 0 at 30 min."""
    if minutes <= 2:
        return 10.0
    return round(max(0.0, 10.0 * (1 - math.log10(minutes / 2) / math.log10(15))), 1)


def _files(run: Path) -> list[Path]:
    out = []
    for root in (run / "out", run / "ws"):
        if root.exists():
            out += [
                p
                for p in root.rglob("*")
                if p.is_file()
                and not any(s in str(p) for s in SKIP_DIRS)
                and not p.name.endswith(".provenance.json")
            ]
    return sorted(out)


def _fits_info(path: Path) -> dict[str, Any]:
    import numpy as np
    from astropy.io import fits
    from astropy.wcs import WCS
    from astropy.wcs.utils import proj_plane_pixel_scales

    info: dict[str, Any] = {"file": path.name}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        with fits.open(path, memmap=True) as hdul:
            image = next((h for h in hdul if h.is_image and h.data is not None), None)
            if image is None:
                table = next((h for h in hdul if hasattr(h, "columns")), None)
                if table is not None:
                    info.update(
                        kind="table", rows=len(table.data), columns=table.columns.names[:15]
                    )
                return info
            data = np.asarray(image.data, dtype=float)
            header = image.header
    while data.ndim > 2:
        data = data[0]
    info.update(kind="image", shape="x".join(map(str, data.shape)))
    try:
        wcs = WCS(header).celestial
        if wcs.has_celestial:
            info["scale_arcsec"] = round(float(np.mean(proj_plane_pixel_scales(wcs))) * 3600, 4)
            c = wcs.pixel_to_world((data.shape[1] - 1) / 2, (data.shape[0] - 1) / 2)
            info["centre"] = f"{c.ra.deg:.5f} {c.dec.deg:+.5f}"
    except Exception:
        pass
    for key in ("BAND", "FILTER", "PSFKIND", "PIXSCALE", "FWHM", "BUNIT"):
        if key in header:
            info[key.lower()] = header[key]
    finite = data[np.isfinite(data)]
    info["nan_fraction"] = round(1 - finite.size / max(data.size, 1), 3)
    if "psf" in path.name.lower() or "PSFKIND" in header:
        info["sum"] = round(float(finite.sum()), 4)
        peak = np.unravel_index(int(np.nanargmax(data)), data.shape)
        info["peak_centred"] = peak == ((data.shape[0] - 1) // 2, (data.shape[1] - 1) // 2)
        from agentic_astronomer.core.psf import measure_fwhm

        scale = info.get("pixscale") or info.get("scale_arcsec")
        if scale:
            fwhm = measure_fwhm(np.nan_to_num(data), float(scale))
            info["fwhm_measured_arcsec"] = None if fwhm is None else round(fwhm, 4)
    return info


def _table_info(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"file": path.name, "kind": "table"}
    try:
        if path.suffix == ".parquet":
            import pyarrow.parquet as pq

            meta = pq.read_metadata(path)
            info.update(rows=meta.num_rows, columns=meta.schema.names[:15])
        else:
            from astropy.table import Table

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fmt = {".csv": "ascii.csv", ".ecsv": "ascii.ecsv"}.get(path.suffix)
                t = Table.read(path, format=fmt) if fmt else Table.read(path)
            info.update(rows=len(t), columns=t.colnames[:15])
    except Exception as exc:
        info["error"] = type(exc).__name__
    return info


def inventory(run: Path) -> dict[str, Any]:
    fits_files, tables, pictures, other = [], [], [], []
    for p in _files(run):
        suffix = p.suffix.lower()
        if suffix in (".fits", ".fit", ".fz") or p.name.endswith(".fits.gz"):
            try:
                info = _fits_info(p)
            except Exception as exc:
                info = {"file": p.name, "error": type(exc).__name__}
            (tables if info.get("kind") == "table" else fits_files).append(info)
        elif suffix in (".csv", ".ecsv", ".parquet", ".vot", ".xml", ".tsv"):
            tables.append(_table_info(p))
        elif suffix in (".png", ".jpg", ".jpeg"):
            pictures.append(p.name)
        elif suffix not in (".log", ".json", ".py", ".txt", ".md", ".sh"):
            other.append(f"{p.name} ({p.stat().st_size // 1024} KB)")
    out: dict[str, Any] = {"n_fits_images": len(fits_files)}
    if len(fits_files) > MAX_LISTED:
        groups: dict[str, int] = {}
        for f in fits_files:
            band = f.get("band") or f.get("filter", "")
            key = f"shape {f.get('shape')} scale {f.get('scale_arcsec')} band {band}"
            groups[key] = groups.get(key, 0) + 1
        out["fits_groups"] = groups
        out["distinct_centres"] = len({f.get("centre") for f in fits_files})
        out["fits_examples"] = fits_files[:8]
    else:
        out["fits"] = fits_files
    out["tables"] = tables[:MAX_LISTED]
    out["pictures"] = pictures[:MAX_LISTED]
    out["n_pictures"] = len(pictures)
    if other:
        out["other_files"] = other[:15]
    return out


def tool_digest(session: Session, limit: int = 60) -> list[str]:
    calls = session.calls
    if len(calls) > limit:
        gap = {
            "name": f"... {len(calls) - limit} calls omitted ...",
            "input": "",
            "error": False,
            "result": "",
        }
        calls = [*calls[: limit - 20], gap, *calls[-20:]]
    lines = []
    for c in calls:
        text = json.dumps(c["input"])[:220] if c["input"] else ""
        result = re.sub(r"\s+", " ", str(c["result"]))[:200]
        lines.append(f"{c['name']}{' [ERROR]' if c['error'] else ''}: {text} -> {result}")
    return lines


def blank(text: str) -> str:
    """Remove run / condition names that would tell the grader which setup it is."""
    text = re.sub(r"2026-\d\d-\d\d-[\w.-]+", "RUN", text)
    return re.sub(r"\b(plain|mcp\+skills|full)\b", "X", text)


def fact_sheet(run: Path) -> dict[str, Any]:
    """Everything the grader (or a person) needs about one run, from files on disk."""
    case = run.name.rsplit("-", 1)[0]
    result_path = run / "result.json"
    result = json.loads(result_path.read_text()) if result_path.exists() else {}
    session = Session.load(run / "stream.jsonl") if (run / "stream.jsonl").exists() else Session()
    minutes = result.get("wall_seconds", 0) / 60
    note = ""
    if not result:
        comp = run.parent.parent / "2026-11-30-v01-comparison" / "results.csv"
        if comp.exists():
            with open(comp, newline="") as fh:
                for row in csv.DictReader(fh):
                    if row["case"] == case and row["run"] == run.parent.name:
                        minutes = float(row["wall_seconds"]) / 60
        note = "The session was cancelled by the user (no result) and counts as not done."
    return {
        "case": case,
        "run": run.parent.name,
        "prompt": result.get("prompt") or "",
        "rubric": RUBRICS.get(case, {}),
        "outcome_checks": [
            f"{'PASS' if o['passed'] else 'FAIL'} {o['name']}: {o['detail'][:200]}"
            for o in result.get("outcome", [])
        ],
        "files": inventory(run),
        "tools": tool_digest(session),
        "answer": (result.get("final_answer") or session.final)[:4000],
        "minutes": round(minutes, 2),
        "cost_usd": result.get("cost_usd"),
        "note": note,
    }


def grader_prompt(facts: dict[str, Any]) -> str:
    r = facts["rubric"]
    body = f"""# Request
{facts["prompt"]}

# Rubric: the perfect result
{r.get("intent", "")}
- product: {r.get("product", "")}
- request: {r.get("request", "")}
- answer: {r.get("answer", "")}

# Automatic outcome checks (measured)
{chr(10).join(facts["outcome_checks"]) or "none"}

# Files produced (measured)
{json.dumps(facts["files"], indent=1, default=str)[:12000]}

# Tool calls
{chr(10).join(facts["tools"])[:9000]}

# Final answer
{facts["answer"]}

{facts["note"]}"""
    return blank(body)


# --- grading -------------------------------------------------------------------------------


def grade(facts: dict[str, Any], model: str = GRADER_MODEL) -> dict[str, Any]:
    cmd = [
        CLAUDE_BIN,
        "-p",
        "--model",
        model,
        "--output-format",
        "json",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
        "--system-prompt",
        GRADER_SYSTEM,
    ]
    proc = subprocess.run(
        cmd,
        input=grader_prompt(facts),
        capture_output=True,
        text=True,
        timeout=900,
        cwd="/tmp",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"grader failed: {proc.stderr[-500:]}")
    reply = json.loads(proc.stdout)
    text = reply.get("result", "")
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise RuntimeError(f"grader gave no JSON: {text[:300]}")
    scores = json.loads(match.group(0))
    for part in ("product", "request", "answer"):
        scores[part]["score"] = max(0, min(WEIGHTS[part], int(scores[part]["score"])))
    scores["grader_cost_usd"] = reply.get("total_cost_usd")
    return scores


def condition_of(run_set: str) -> str:
    return "plain" if "plain" in run_set else "mcp+skills"


def score_run(run: Path, out: Path, force: bool, model: str) -> dict[str, Any] | None:
    case = run.name.rsplit("-", 1)[0]
    if case not in RUBRICS:
        return None
    dest = out / "runs" / f"{run.parent.name}__{run.name}.json"
    if dest.exists() and not force:
        record = json.loads(dest.read_text())
    else:
        facts = fact_sheet(run)
        scores = grade(facts, model)
        record = {"facts": facts, "scores": scores}
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(record, indent=1, default=str))
    s, facts = record["scores"], record["facts"]
    eff = efficiency_score(facts["minutes"])
    total = s["product"]["score"] + s["request"]["score"] + s["answer"]["score"] + eff
    return {
        "case": case,
        "condition": condition_of(run.parent.name),
        "run_set": run.parent.name,
        "product": s["product"]["score"],
        "request": s["request"]["score"],
        "answer": s["answer"]["score"],
        "efficiency": eff,
        "total": round(max(1.0, total), 1),
        "minutes": facts["minutes"],
        "summary": s.get("summary", ""),
        "product_evidence": s["product"]["evidence"],
        "request_evidence": s["request"]["evidence"],
        "answer_evidence": s["answer"]["evidence"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("run_sets", nargs="+")
    parser.add_argument("--out", required=True)
    parser.add_argument("--force", action="store_true", help="re-grade runs already graded")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--model", default=GRADER_MODEL)
    args = parser.parse_args()
    out = Path(args.out)
    runs = [r for s in args.run_sets for r in sorted(Path(s).glob("*-[0-9]")) if r.is_dir()]
    with ThreadPoolExecutor(args.jobs) as pool:
        futures = [pool.submit(score_run, r, out, args.force, args.model) for r in runs]
        rows = []
        for r, f in zip(runs, futures, strict=True):
            try:
                row = f.result()
            except Exception as exc:
                print(f"{r.parent.name}/{r.name}: {exc}", file=sys.stderr)
                continue
            if row:
                rows.append(row)
                print(
                    f"{row['case']:3} {row['condition']:10} {row['total']:5.1f}  "
                    f"{row['summary'][:90]}"
                )
    rows.sort(key=lambda x: (x["case"], x["condition"]))
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "scores.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {out / 'scores.csv'} ({len(rows)} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
