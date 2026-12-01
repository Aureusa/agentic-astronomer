"""Graded-score figure for the README: per-task scores (by hand) plain vs agentic-astronomer,
and the automatic grader against the hand scores.

    python evals/plot_scores.py <scores dir> [--out docs/figures/eval-v0.1-scores.png]

Left: one row per task, the two hand scores (1-100) joined by a line, sorted by the gap,
with the means on top. Right: grader total against hand total for every run. Colours are
the same validated pair as plot.py (blue / orange); identity is also given by the legend
and the direct labels on the mean row.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from plot import CASE_NAMES, COLOURS, GRID, INK, LABELS, SECONDARY

CASE_NAMES = {**CASE_NAMES, "P1": "Euclid VIS PSF", "P2": "PSFs of five telescopes"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("scores")
    parser.add_argument("--out", default="docs/figures/eval-v0.1-scores.png")
    args = parser.parse_args()
    folder = Path(args.scores)
    human = pd.read_csv(folder / "human_scores.csv")
    grader = pd.read_csv(folder / "scores.csv")

    piv = human.pivot_table(index="case", columns="condition", values="total")
    piv = piv.assign(gap=piv["mcp+skills"] - piv["plain"]).sort_values("gap")
    means = human.groupby("condition").total.mean()

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9})
    fig, (ax, ax2) = plt.subplots(
        1, 2, figsize=(11, 0.32 * len(piv) + 2.2), gridspec_kw={"width_ratios": [2.4, 1]}
    )

    rows = [*list(piv.index), "mean"]
    for y, case in enumerate(rows):
        if case == "mean":
            a, b = means["plain"], means["mcp+skills"]
        else:
            a, b = piv.loc[case, "plain"], piv.loc[case, "mcp+skills"]
        ax.plot([a, b], [y, y], color=GRID if case != "mean" else SECONDARY, lw=2, zorder=1)
        size = 70 if case != "mean" else 120
        ax.scatter(
            [a],
            [y],
            s=size * 1.9,
            color=COLOURS["plain"],
            zorder=2,
            edgecolor=COLOURS["plain"],
            lw=1,
        )
        ax.scatter(
            [b], [y], s=size, color=COLOURS["mcp+skills"], zorder=3, edgecolor="white", lw=1.5
        )
        if case == "mean":
            ax.text(a - 3, y, f"{a:.0f}", ha="right", va="center", color=INK, fontsize=9)
            ax.text(b + 3, y, f"{b:.0f}", ha="left", va="center", color=INK, fontsize=9)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(
        [f"{c}  {CASE_NAMES.get(c, '')}" for c in piv.index] + ["Mean over 19 tasks"],
        color=INK,
    )
    ax.get_yticklabels()[-1].set_fontweight("bold")
    ax.axhline(len(rows) - 1.5, color=GRID, lw=0.8)
    ax.set_xlim(-4, 106)
    ax.set_xlabel(
        "score by hand (1-100: product 50, request 20, answer 20, efficiency 10)", color=SECONDARY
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
    ax.set_title(
        "Each task scored by hand, sorted by the difference", loc="left", color=INK, fontsize=10.5
    )

    m = human.merge(grader, on=["case", "run_set"], suffixes=("_h", "_g"))
    for cond in ("plain", "mcp+skills"):
        sel = m[m.condition_h == cond]
        ax2.scatter(
            sel.total_g, sel.total_h, s=34, color=COLOURS[cond], edgecolor="white", lw=1, zorder=3
        )
    ax2.plot([0, 100], [0, 100], color=SECONDARY, ls=":", lw=1)
    r = np.corrcoef(m.total_h, m.total_g)[0, 1]
    mad = (m.total_h - m.total_g).abs().mean()
    ax2.text(
        3, 96, f"r = {r:.2f}\nmean |difference| = {mad:.0f}", va="top", color=INK, fontsize=8.5
    )
    ax2.set_xlim(0, 102)
    ax2.set_ylim(0, 102)
    ax2.set_xlabel("automatic grader", color=SECONDARY)
    ax2.set_ylabel("by hand", color=SECONDARY)
    for side in ("top", "right"):
        ax2.spines[side].set_visible(False)
    ax2.tick_params(colors=SECONDARY, length=0)
    ax2.grid(True, color=GRID, lw=0.6)
    ax2.set_axisbelow(True)
    ax2.set_title(
        "Automatic grader vs by hand (38 runs)", loc="left", color=INK, fontsize=10.5, pad=24
    )

    fig.suptitle(
        f"agentic-astronomer v0.1: graded scores, {len(piv)} tasks, "
        "Claude Sonnet 5.5, one run each",
        x=0.01,
        ha="left",
        color=INK,
        fontsize=12,
        y=1.01,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.legend(
        handles=handles,
        loc="upper left",
        bbox_to_anchor=(0.01, 0.975),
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
