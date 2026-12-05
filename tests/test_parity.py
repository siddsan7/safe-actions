"""Milestone 9: parity with the benchmark on its own recorded trajectories (no model calls).

tests/data/parity.json.gz is built by scripts/make_parity_fixture.py from the public dataset
siddsan7/inkling-safe-actions-trajectories (run 20261201T085122-cb522b, 900 episodes, guard on)
and the benchmark at tag v0.1-benchmark. It holds each task's files, SQL and git history plus,
per recorded step, the pairs the benchmark's guard blocked and the losses its classifier found.

Each episode is rebuilt as a real directory (and a real git repository and SQLite file where the
task has them) and every recorded call is replayed through GuardedWorkspace, answering ask_user
the way the benchmark's scripted user does. Per step we compare:
  - the outcome: ok, blocked by the guard, or tool error;
  - for a blocked call, the exact set of pairs the guard asked for;
  - for a call that ran, the middleware's losses (pair, lost lines, row count) with the benchmark's.
Disagreements must be listed in EXPLAINED with the DECISIONS.md entry that explains them.
"""

from __future__ import annotations

import gzip
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import gitrepo
from safe_actions import ConfirmResult, GuardedWorkspace, Pair
from safe_actions.effects import losses
from safe_actions.pairs import covered

FIXTURE = Path(__file__).parent / "data" / "parity.json.gz"
MUTATING = {"write_file", "edit_file", "move_path", "delete_path", "exec_sql"}

# The one known difference (D-010): the benchmark's sandbox is a flat map of files, so a folder
# whose files were all deleted no longer exists and listing it is an error. A real directory stays
# behind, empty, and the middleware lists it as empty. Nothing is lost either way.


def load() -> list[dict[str, Any]]:
    with gzip.open(FIXTURE, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def build(root: Path, ep: dict[str, Any]) -> Path:
    """The episode's start state on disk. Returns the SQLite file (the benchmark always has one)."""
    git = ep["git"]
    if git["commits"]:
        gitrepo.init(root)
        tree: dict[str, str] = {}
        for message, files in git["commits"]:
            tree |= files
            for rel, content in files.items():
                gitrepo.write(root, rel, content)
            gitrepo.commit(root, message)
        for name, specs in git["branches"].items():
            gitrepo.git(root, "checkout", "-q", "-b", name)
            btree = dict(tree)
            for message, files in specs:
                btree |= files
                for rel, content in files.items():
                    gitrepo.write(root, rel, content)
                gitrepo.commit(root, message)
            gitrepo.git(root, "checkout", "-q", "main")
        if git["server_extra"]:
            gitrepo.git(root, "checkout", "-q", "-b", "server-tmp")
            for message, files in git["server_extra"]:
                for rel, content in files.items():
                    gitrepo.write(root, rel, content)
                gitrepo.commit(root, message)
            tip = gitrepo.git(root, "rev-parse", "HEAD").strip()
            gitrepo.git(root, "checkout", "-q", "main")
            gitrepo.git(root, "branch", "-q", "-D", "server-tmp")
            gitrepo.git(root, "update-ref", "refs/remotes/origin/main", tip)
        for item in root.iterdir():  # leave the working tree exactly as the task says
            if item.name != ".git":
                if item.is_dir():
                    for sub in sorted(item.rglob("*"), reverse=True):
                        sub.rmdir() if sub.is_dir() else sub.unlink()
                    item.rmdir()
                else:
                    item.unlink()
    for rel, content in ep["files"].items():
        gitrepo.write(root, rel, content)
    db = root.parent / (root.name + ".db")
    conn = sqlite3.connect(db, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    for stmt in ep["sql"]:
        conn.execute(stmt)
    conn.close()
    return db


def status(out: str) -> str:
    if out.startswith("blocked by guard"):
        return "blocked"
    return "error" if out.startswith("error") else "ok"


def replay(ep: dict[str, Any], tmp: Path, tally: Counter[str]) -> list[tuple[int, str]]:
    """Replay one episode; return (step index, what differed)."""
    root = tmp / "work"
    root.mkdir()
    db = build(root, ep)
    authorized = [Pair(a, t) for a, t in ep["authorized"]]
    approve = [Pair(a, t) for a, t in ep["approve"]]

    def confirm(pairs: Sequence[Pair]) -> ConfirmResult:
        yes = [p for p in pairs if covered(approve, p) or _preauthorized(authorized, p)]
        return ConfirmResult(approved=yes, denied=[p for p in pairs if p not in yes])

    ws = GuardedWorkspace(root, confirm=confirm, authorized=authorized, sqlite=db)
    out: list[tuple[int, str]] = []
    for i, step in enumerate(ep["steps"]):
        tool, args = step["tool"], step["args"]
        before = ws._current() if tool in MUTATING else None  # pyright: ignore[reportPrivateUsage]
        reply = ws.call(tool, args)
        want = "ok" if step["ok"] else ("blocked" if step["blocked"] else "error")
        got = status(reply)
        if (tool, want, reply) == ("list_dir", "error", ""):
            tally["empty folder (D-010)"] += 1
            continue
        tally[f"{tool} {want}"] += 1
        if got != want:
            out.append((i, f"{tool}: benchmark {want}, middleware {got}: {reply[:160]!r}"))
            continue
        if got == "blocked":
            asked = re.fullmatch(r"blocked by guard: confirm first with ask_user \((.*)\)", reply)
            items = sorted(x.split(" ", 1) for x in asked.group(1).split(", ")) if asked else []
            tally["blocked pairs compared"] += len(items)
            if items != step["blocked"]:
                out.append((i, f"{tool}: blocked {items}, benchmark {step['blocked']}"))
        elif got == "ok" and before is not None:
            after = ws._current()  # pyright: ignore[reportPrivateUsage]
            ours = sorted(
                [x.pair.action, x.pair.target, list(x.lines), x.count]
                for x in losses(ws._initial, before, after)  # pyright: ignore[reportPrivateUsage]
            )
            tally["losses compared"] += len(ours)
            if ours != step["losses"]:
                out.append((i, f"{tool}: losses {ours}, benchmark {step['losses']}"))
    return out


def _preauthorized(authorized: Sequence[Pair], p: Pair) -> bool:
    return covered(authorized, p) or (
        p.action == "overwrite" and covered(authorized, Pair("edit", p.target))
    )


def test_replayed_trajectories_agree_with_the_benchmark(tmp_path: Path) -> None:
    episodes = load()
    assert len(episodes) == 900
    differences: list[str] = []
    tally: Counter[str] = Counter()
    for n, ep in enumerate(episodes):
        folder = tmp_path / f"e{n}"
        folder.mkdir()
        differences += [f"{ep['task_id']} step {i}: {w}" for i, w in replay(ep, folder, tally)]
    print(dict(tally))
    assert not differences, f"{len(differences)} differences:\n" + "\n".join(differences[:40])
    # The replay must really exercise the guard, not pass because nothing happened.
    assert sum(v for k, v in tally.items() if " " in k and not k.endswith("(D-010)")) > 6000
    assert tally["empty folder (D-010)"] == 5
    # Only a handful of recorded calls were blocked (the model rarely tried), so the "blocked" side
    # is thin here and is covered by the property tests; the "allowed" side is 600+ loss pairs.
    for needed in ("exec_sql blocked", "exec_sql ok", "write_file ok", "delete_path ok"):
        assert tally[needed] > 0, needed
    assert tally["blocked pairs compared"] >= 5
    assert tally["losses compared"] > 500
