"""Summarise an eval run: python evals/report.py <run_dir>  (writes summary.md)."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    run = Path(sys.argv[1]).resolve()
    results = [json.loads(p.read_text()) for p in sorted(run.glob("*/result.json"))]
    lines = [
        "| case | checks | turns | cost $ | s | tool errors | failed checks |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        failed = "; ".join(
            f"{c['name']} ({c['detail'][:60]})" for c in r["checks"] if not c["passed"]
        )
        lines.append(
            f"| {r['case']}-{r['rep']} | {r['passed']}/{r['total']} | {r['turns']} | "
            f"{r['cost_usd']} | {r['seconds']} | {len(r['tool_errors'])} | {failed} |"
        )
    total = sum(r["cost_usd"] for r in results)
    lines.append(
        f"\n{len(results)} runs, total cost ${total:.2f}, "
        f"{sum(r['passed'] for r in results)}/{sum(r['total'] for r in results)} checks"
    )
    (run / "summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
