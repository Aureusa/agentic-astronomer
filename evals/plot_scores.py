"""Graded-score figure for the README: per-task scores, plain vs skyhound.

    python evals/plot_scores.py <scores dir> [--out docs/figures/eval-v0.1-scores.png]

One row per task: the two graded scores (1-100, from ``score.py``'s ``scores.csv``) joined
by a line, sorted by the difference, with the means on top. Colours are the same validated
pair as plot.py (blue / orange); identity is also given by the legend and the direct labels
on the mean row. Ties show as an orange ring around the blue dot.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from plot import CASE_NAMES, COLOURS, GRID, INK, LABELS, SECONDARY

CASE_NAMES = {**CASE_NAMES, "P1": "Euclid VIS PSF", "P2": "PSFs of five telescopes"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scores")
    parser.add_argument("--out", default="docs/figures/eval-v0.1-scores.png")
    args = parser.parse_args()
    scores = pd.read_csv(Path(args.scores) / "scores.csv")

    piv = scores.pivot_table(index="case", columns="condition", values="total")
    piv = piv.assign(gap=piv["mcp+skills"] - piv["plain"]).sort_values("gap")
    means = scores.groupby("condition").total.mean()

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9})
    fig, ax = plt.subplots(figsize=(8.6, 0.32 * len(piv) + 2.0))
    rows = [*list(piv.index), "mean"]
    for y, case in enumerate(rows):
        if case == "mean":
            a, b = means["plain"], means["mcp+skills"]
        else:
            a, b = piv.loc[case, "plain"], piv.loc[case, "mcp+skills"]
        ax.plot([a, b], [y, y], color=GRID if case != "mean" else SECONDARY, lw=2, zorder=1)
        size = 70 if case != "mean" else 120
        ax.scatter(
            [a], [y], s=size * 1.9, color=COLOURS["plain"], zorder=2, edgecolor=COLOURS["plain"]
        )
        ax.scatter(
            [b], [y], s=size, color=COLOURS["mcp+skills"], zorder=3, edgecolor="white", lw=1.5
        )
        if case == "mean":
            ax.text(a - 3, y, f"{a:.0f}", ha="right", va="center", color=INK, fontsize=9)
            ax.text(b + 3, y, f"{b:.0f}", ha="left", va="center", color=INK, fontsize=9)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(
        [f"{c}  {CASE_NAMES.get(c, '')}" for c in piv.index] + [f"Mean over {len(piv)} tasks"],
        color=INK,
    )
    ax.get_yticklabels()[-1].set_fontweight("bold")
    ax.axhline(len(rows) - 1.5, color=GRID, lw=0.8)
    ax.set_xlim(-4, 106)
    ax.set_xlabel(
        "graded score (1-100: product 50, request 20, answer 20, efficiency 10)", color=SECONDARY
    )
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.tick_params(length=0, colors=SECONDARY)
    ax.xaxis.grid(True, color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    handles = [
        plt.Line2D([], [], marker="o", ls="", color=COLOURS[c], markersize=8, label=LABELS[c])
        for c in ("mcp+skills", "plain")
    ]
    fig.suptitle(
        f"skyhound v0.1: graded scores, {len(piv)} tasks, Claude Sonnet 5.5, one run each",
        x=0.01,
        ha="left",
        color=INK,
        fontsize=12,
        y=1.0,
    )
    fig.text(
        0.01,
        0.962,
        "Sorted by the difference. Scored by an automatic grader against per-task rubrics, "
        "checked against hand scores.",
        color=SECONDARY,
        fontsize=8.5,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.925))
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.01, 0.95),
        ncol=2,
        frameon=False,
        fontsize=9,
        handletextpad=0.3,
        columnspacing=1.5,
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=200, bbox_inches="tight", facecolor="white")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
