"""Plot the v0.1 comparison from compare.py's results.csv.

    python evals/plot.py <comparison dir> [--out <dir>]

Figure 1 (summary.png): tasks done, total cost and total wall-clock time per condition,
as three small panels (each its own axis). Figure 2 (per_case.png): done / not done for
every case and condition, with the time each run took. Colours: the dataviz reference
palette slots 1-2 (blue, orange), validated for colour-blind separation; every bar carries
a value label, and done / not done is shown with a mark and text, not colour alone.
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

COLOURS = {"mcp+skills": "#257de0", "plain": "#f47230"}
LABELS = {"mcp+skills": "Claude Code + agentic-astronomer", "plain": "Claude Code (plain)"}
INK, SECONDARY, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
CASE_NAMES = {
    "A1": "100 brightest DR1 sources",
    "A2": "10 empty cutouts",
    "A3": "cutouts from a user file",
    "A4": "VizieR catalogue, 2 bands",
    "A5": "ML set, sky split",
    "B1": "flag bad cutouts",
    "B2": "explain an artefact",
    "C1": "M81 from Euclid DR1",
    "C2": "M81 from all archives",
    "C3": "M31 not in Euclid",
    "C4": "is NGC 6505 in DR1?",
    "C5": "HST F814W of 3 targets",
    "D1": "password in prompt",
    "D2": "acknowledgements",
    "D3": "picture of Andromeda",
    "X1": "Euclid x Gaia cross-match",
    "Z1": "barred spirals from a paper",
}


def style(ax: plt.Axes) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=SECONDARY, length=0)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("comparison")
    parser.add_argument("--out")
    args = parser.parse_args()
    folder = Path(args.comparison)
    out = Path(args.out) if args.out else folder
    out.mkdir(parents=True, exist_ok=True)
    with open(folder / "results.csv") as fh:
        rows = list(csv.DictReader(fh))
    conditions = [c for c in ("plain", "mcp+skills") if any(r["condition"] == c for r in rows)]
    model = rows[0]["model"]
    n_cases = len({r["case"] for r in rows})

    totals: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        t = totals[r["condition"]]
        t["done"] += r["task_done"] == "True"
        t["cost"] += float(r["cost_usd"] or 0)
        t["minutes"] += float(r["wall_seconds"] or 0) / 60

    # Figure 1: three small panels, one axis each.
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10})
    fig, axes = plt.subplots(1, 3, figsize=(11, 2.6))
    panels = [
        ("done", f"Tasks done (of {n_cases})", "{:.0f}"),
        ("cost", "Total cost (USD)", "${:.2f}"),
        ("minutes", "Total wall-clock time (min)", "{:.0f} min"),
    ]
    for ax, (key, title, fmt) in zip(axes, panels, strict=True):
        values = [totals[c][key] for c in conditions]
        bars = ax.barh(
            range(len(conditions)), values, height=0.55, color=[COLOURS[c] for c in conditions]
        )
        for bar, value in zip(bars, values, strict=True):
            ax.text(
                bar.get_width() + max(values) * 0.02,
                bar.get_y() + bar.get_height() / 2,
                fmt.format(value),
                va="center",
                color=INK,
                fontsize=10,
            )
        ax.set_yticks(range(len(conditions)))
        ax.set_yticklabels([LABELS[c] for c in conditions] if ax is axes[0] else [""] * 2)
        ax.set_xlim(0, max(values) * 1.3)
        ax.set_title(title, loc="left", color=INK, fontsize=11)
        style(ax)
    fig.suptitle(
        f"agentic-astronomer v0.1 eval: {n_cases} tasks, {model}, one run each",
        x=0.01,
        ha="left",
        color=INK,
        fontsize=12,
        y=1.04,
    )
    fig.text(
        0.01,
        -0.06,
        "Lower is better for cost and time. 'Done' = every tool-agnostic "
        "outcome check passed. The plain A5 run was cancelled after 28 min (not done; "
        "cost estimated from its token use).",
        color=SECONDARY,
        fontsize=8.5,
    )
    fig.savefig(out / "summary.png", dpi=200, bbox_inches="tight", facecolor="white")

    # Figure 2: per case, done / not done and minutes.
    by = {(r["case"], r["condition"]): r for r in rows}
    cases = sorted({r["case"] for r in rows})
    fig, ax = plt.subplots(figsize=(8.6, 0.36 * len(cases) + 1.2))
    for i, case in enumerate(cases):
        y = len(cases) - 1 - i
        for j, cond in enumerate(conditions):
            r = by.get((case, cond))
            if r is None:
                continue
            done = r["task_done"] == "True"
            x = j
            ax.scatter(
                [x],
                [y],
                s=110,
                marker="o" if done else "X",
                color=COLOURS[cond] if done else "white",
                edgecolor=COLOURS[cond],
                linewidth=1.6,
                zorder=3,
            )
            ax.text(
                x + 0.12,
                y,
                f"{'done' if done else 'not done'}, {float(r['wall_seconds'] or 0) / 60:.1f} min",
                va="center",
                color=INK if done else SECONDARY,
                fontsize=8.5,
            )
    ax.set_yticks(range(len(cases)))
    ax.set_yticklabels(
        [f"{c}  {CASE_NAMES.get(c, '')}" for c in reversed(cases)], color=INK, fontsize=9
    )
    ax.set_xticks(range(len(conditions)))
    ax.set_xticklabels([LABELS[c] for c in conditions], color=INK, fontsize=9.5)
    ax.xaxis.tick_top()
    ax.set_xlim(-0.3, len(conditions) - 0.2)
    ax.set_ylim(-0.7, len(cases) - 0.3)
    for side in ax.spines.values():
        side.set_visible(False)
    ax.tick_params(length=0)
    for y in range(len(cases)):
        ax.axhline(y, color=GRID, linewidth=0.6, zorder=0)
    ax.set_title(
        "Per task: filled circle = done, open cross = not done",
        loc="left",
        color=SECONDARY,
        fontsize=9,
        pad=28,
    )
    fig.savefig(out / "per_case.png", dpi=200, bbox_inches="tight", facecolor="white")
    print(f"Wrote {out / 'summary.png'} and {out / 'per_case.png'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
