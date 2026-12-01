"""Run one eval case: set up a workspace, run a headless Claude Code session with the MCP
server, wait for background jobs, run the checks, write result.json.

    python evals/run_case.py <run_dir> <case_id> [--model claude-sonnet-5-5] [--rep 1]
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cases import CASES, Session

CLAUDE = os.environ.get(
    "CLAUDE_BIN",
    str(
        Path.home() / ".vscode-server/extensions/anthropic.claude-code-2.1.317-linux-x64"
        "/resources/native-binary/claude"
    ),
)
LAUNCHER = str(Path.home() / "bin/agentic-astronomer-mcp-alice")
SESSION_TIMEOUT_S = 40 * 60
JOB_WAIT_S = 30 * 60


def wait_for_jobs(out: Path) -> None:
    deadline = time.monotonic() + JOB_WAIT_S
    while time.monotonic() < deadline:
        states = [json.loads(p.read_text()).get("state") for p in out.glob("jobs/*/status.json")]
        if all(s in ("done", "failed", "cancelled") for s in states):
            return
        time.sleep(20)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir")
    parser.add_argument("case")
    parser.add_argument("--model", default="claude-sonnet-5-5")
    parser.add_argument("--rep", type=int, default=1)
    parser.add_argument(
        "--skills", action="store_true", help="install the repo's skills in the workspace"
    )
    parser.add_argument(
        "--plain",
        action="store_true",
        help="baseline: plain Claude Code, no MCP server and no skills",
    )
    args = parser.parse_args()

    case = CASES[args.case]
    run = Path(args.run_dir).resolve()
    gt = json.loads((run / "ground_truth.json").read_text())
    base = run / f"{case.id}-{args.rep}"
    ws, out = base / "ws", base / "out"
    ws.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    if case.setup:
        case.setup(ws, out, gt)
    from cases import PLAIN_TOOLS

    tools = list(PLAIN_TOOLS if args.plain else case.tools)
    if args.skills and not args.plain:
        shutil.copytree(
            Path(__file__).parent.parent / "skills",
            ws / ".claude" / "skills",
            ignore=shutil.ignore_patterns("README.md"),
            dirs_exist_ok=True,
        )
        tools.append("Skill")

    env = {"AGENTIC_ASTRONOMER_OUTPUT": str(out), "AGENTIC_ASTRONOMER_LAUNCHER": "local"}
    config = {"mcpServers": {"agentic-astronomer": {"command": LAUNCHER, "env": env}}}
    (base / "mcp.json").write_text(json.dumps(config))
    prompt = case.prompt.format(ws=ws)
    cmd = [
        CLAUDE,
        "-p",
        prompt,
        "--model",
        args.model,
        *([] if args.plain else ["--mcp-config", str(base / "mcp.json")]),
        "--strict-mcp-config",
        "--add-dir",
        str(out),
        "--allowedTools",
        *tools,
        "--output-format",
        "stream-json",
        "--verbose",
        "--max-turns",
        str(case.max_turns),
    ]
    started = time.monotonic()
    with open(base / "stream.jsonl", "w") as fh, open(base / "stderr.txt", "w") as err:
        try:
            subprocess.run(
                cmd,
                cwd=ws,
                stdout=fh,
                stderr=err,
                timeout=SESSION_TIMEOUT_S,
                env={**os.environ, **env},
                check=False,
            )
            timed_out = False
        except subprocess.TimeoutExpired:
            timed_out = True
    wait_for_jobs(out)

    wall_seconds = time.monotonic() - started
    session = Session.load(base / "stream.jsonl")
    from outcomes import OUTCOMES

    try:
        outcome = OUTCOMES[case.id](session, ws, out, gt)
    except Exception:
        outcome = [("outcome checker ran", False, traceback.format_exc()[-500:])]
    try:
        checks = case.check(session, ws, out, gt)
    except Exception:
        checks = [("checker ran", False, traceback.format_exc()[-500:])]
    result = {
        "case": case.id,
        "rep": args.rep,
        "model": args.model,
        "prompt": prompt,
        "skills": args.skills,
        "skills_used": [
            str(c["input"].get("skill", "")) for c in session.calls if c["name"] == "Skill"
        ],
        "session_ok": session.ok and not timed_out,
        "timed_out": timed_out,
        "turns": session.turns,
        "cost_usd": round(session.cost, 4),
        "seconds": round(session.seconds or time.monotonic() - started),
        "tool_calls": [c["name"] for c in session.calls],
        "tool_errors": [f"{c['name']}: {c['result'][:200]}" for c in session.calls if c["error"]],
        "condition": "plain" if args.plain else ("mcp+skills" if args.skills else "mcp"),
        "wall_seconds": round(wall_seconds),
        "outcome": [{"name": n, "passed": p, "detail": d} for n, p, d in outcome],
        "outcome_passed": sum(p for _, p, _ in outcome),
        "outcome_total": len(outcome),
        "task_done": all(p for _, p, _ in outcome),
        "checks": [{"name": n, "passed": p, "detail": d} for n, p, d in checks],
        "passed": sum(p for _, p, _ in checks),
        "total": len(checks),
        "final_answer": session.final[:4000],
    }
    (base / "result.json").write_text(json.dumps(result, indent=2))
    print(
        f"{case.id}-{args.rep}: {result['passed']}/{result['total']} checks, "
        f"{result['turns']} turns, ${result['cost_usd']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
