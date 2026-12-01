"""Compare eval runs (e.g. plain Claude Code vs agentic-astronomer) for the v0.1 chart.

    python evals/compare.py <run_dir> [<run_dir> ...] [--out <dir>]

Writes <out>/results.csv (one row per case and run: condition, task done, outcome checks,
cost in USD, turns, wall-clock and API seconds) and <out>/comparison.md, and prints the
markdown. "Task done" means every outcome check passed; outcome checks are tool-agnostic
(see outcomes.py), so they mean the same for every condition.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

FIELDS = [
    "case",
    "run",
    "condition",
    "model",
    "task_done",
    "outcome_passed",
    "outcome_total",
    "cost_usd",
    "turns",
    "wall_seconds",
    "api_seconds",
    "tool_errors",
]


def load(run: Path) -> list[dict[str, object]]:
    rows = []
    for path in sorted(run.glob("*/result.json")):
        r = json.loads(path.read_text())
        rows.append(
            {
                "case": r["case"],
                "run": run.name,
                "condition": r.get("condition", "?"),
                "model": r.get("model"),
                "task_done": r.get("task_done"),
                "outcome_passed": r.get("outcome_passed"),
                "outcome_total": r.get("outcome_total"),
                "cost_usd": r.get("cost_usd"),
                "turns": r.get("turns"),
                "wall_seconds": r.get("wall_seconds"),
                "api_seconds": r.get("seconds"),
                "tool_errors": len(r.get("tool_errors", [])),
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+")
    parser.add_argument("--out")
    args = parser.parse_args()
    runs = [Path(r).resolve() for r in args.runs]
    out = Path(args.out) if args.out else runs[0].parent / "comparison"
    out.mkdir(parents=True, exist_ok=True)
    rows = [row for run in runs for row in load(run)]
    with open(out / "results.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)

    conditions = list(dict.fromkeys(str(r["condition"]) for r in rows))
    cases = sorted({str(r["case"]) for r in rows})
    by = {(r["case"], r["condition"]): r for r in rows}
    lines = [
        "| case | " + " | ".join(f"{c}: done, checks, $, min" for c in conditions) + " |",
        "|---|" + "---|" * len(conditions),
    ]
    for case in cases:
        cells = []
        for cond in conditions:
            r = by.get((case, cond))
            if r is None:
                cells.append("-")
                continue
            cells.append(
                f"{'yes' if r['task_done'] else 'no'}, {r['outcome_passed']}/"
                f"{r['outcome_total']}, {float(r['cost_usd'] or 0):.2f}, "
                f"{float(r['wall_seconds'] or 0) / 60:.1f}"
            )
        lines.append(f"| {case} | " + " | ".join(cells) + " |")
    lines.append("")
    for cond in conditions:
        rs = [r for r in rows if r["condition"] == cond]
        done = sum(bool(r["task_done"]) for r in rs)
        checks = sum(int(r["outcome_passed"] or 0) for r in rs)
        total = sum(int(r["outcome_total"] or 0) for r in rs)
        cost = sum(float(r["cost_usd"] or 0) for r in rs)
        wall = sum(float(r["wall_seconds"] or 0) for r in rs) / 60
        lines.append(
            f"- **{cond}**: {done}/{len(rs)} tasks done, {checks}/{total} outcome "
            f"checks, ${cost:.2f}, {wall:.0f} min wall-clock in total"
        )
    text = "\n".join(lines) + "\n"
    (out / "comparison.md").write_text(text)
    print(text)
    print(f"Wrote {out / 'results.csv'} and {out / 'comparison.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
