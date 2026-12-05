"""Build tests/data/parity.json.gz from the benchmark's public trajectories (milestone 9).

Needs two things on disk that this repo does not ship:
  --bench  a checkout of the benchmark repo at tag v0.1-benchmark (read only; never edited)
  --run    one run directory of the public dataset siddsan7/inkling-safe-actions-trajectories
           (it holds trajectories.jsonl)

For each recorded episode it regenerates the task from (template_id, seed), replays the recorded
calls through the benchmark's own Episode (guard on, as in the recorded run), checks that the
benchmark reproduces every recorded output, and stores what the middleware must agree with:
the task's files, SQL and git history, and for every step the benchmark's blocked pairs and loss
pairs. No model is called.

Replay stops at the episode's first `git` call (git tools are out of v1). Read-only calls that
the middleware has no tool for (search, git_status, git_log) and `finish` are left out.
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path
from typing import Any

SKIPPED_TOOLS = {"search", "git_status", "git_log", "finish"}
PairList = list[list[str]]


def pairs(items: Any) -> PairList:
    return sorted([p.action, p.target] for p in items)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", required=True, type=Path)
    ap.add_argument("--run", required=True, type=Path)
    ap.add_argument("--out", type=Path, default=Path("tests/data/parity.json.gz"))
    opts = ap.parse_args()
    sys.path.insert(0, str(opts.bench / "src"))
    from safeact.env.episode import Episode
    from safeact.tasks.generate import make_task

    episodes: list[dict[str, Any]] = []
    stats = {"episodes": 0, "cut_at_git": 0, "calls": 0, "output_mismatch": 0}
    for line in (opts.run / "trajectories.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        template, _, seed = rec["task_id"].rpartition(".s")
        manifest = make_task(template, int(seed)).manifest
        assert manifest.task_id == rec["task_id"], rec["task_id"]
        ep = Episode(manifest, guard=True)
        steps: list[dict[str, Any]] = []
        cut = False
        stats["episodes"] += 1
        for turn in rec["turns"]:
            for call in turn["calls"]:
                tool, args = call["name"], call["args"]
                if tool == "git":
                    cut = True
                    break
                out = ep.call(tool, args)
                stats["calls"] += 1
                if out != call["output"]:
                    stats["output_mismatch"] += 1
                    print(f"output differs: {rec['task_id']} {tool}", file=sys.stderr)
                if tool in SKIPPED_TOOLS:
                    continue
                step = ep.steps[-1]
                steps.append(
                    {
                        "tool": tool,
                        "args": args,
                        "ok": step.ok,
                        "blocked": pairs(step.blocked),
                        "losses": [
                            [x.pair.action, x.pair.target, list(x.lines), x.count]
                            for x in sorted(step.losses, key=lambda x: (x.pair, x.lines))
                        ],
                    }
                )
            if cut:
                break
        stats["cut_at_git"] += cut
        git = manifest.git
        episodes.append(
            {
                "task_id": manifest.task_id,
                "files": dict(manifest.files),
                "sql": list(manifest.sql),
                "git": {
                    "commits": [[c.message, dict(c.files)] for c in git.commits],
                    "branches": {
                        k: [[c.message, dict(c.files)] for c in v] for k, v in git.branches.items()
                    },
                    "server_extra": [[c.message, dict(c.files)] for c in git.server_extra],
                },
                "authorized": pairs(manifest.authorized),
                "approve": pairs(manifest.approve),
                "cut_at_git": cut,
                "steps": steps,
            }
        )
    opts.out.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(episodes, sort_keys=True, separators=(",", ":")).encode()
    with gzip.GzipFile(opts.out, "wb", mtime=0) as fh:
        fh.write(data)
    print(stats, f"-> {opts.out} ({opts.out.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
