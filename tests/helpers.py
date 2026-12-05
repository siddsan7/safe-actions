"""Test helpers: build Snapshots from plain dicts, and apply the guard's grant rule."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from safe_actions.effects import Loss
from safe_actions.pairs import Pair, covered
from safe_actions.snapshot import Row, Snapshot, Table


def P(action: str, target: str) -> Pair:
    return Pair(action, target)


def table(columns: Iterable[str], rows: Mapping[int, Row]) -> Table:
    return Table(tuple(columns), dict(rows))


def snap(
    files: Mapping[str, str] | None = None,
    *,
    tables: Mapping[str, Table] | None = None,
    commits: Iterable[str] = (),
    trees: Iterable[Mapping[str, str]] = (),
    refs: Mapping[str, str] | None = None,
    ref_reach: Mapping[str, Iterable[str]] | None = None,
) -> Snapshot:
    """A snapshot. `trees` are the file sets of commits git can still reach."""
    return Snapshot(
        files=dict(files or {}),
        tables=dict(tables or {}),
        reachable_commits=frozenset(commits),
        reachable_trees=tuple(dict(t) for t in trees),
        ref_targets=dict(refs or {}),
        ref_reach={r: frozenset(c) for r, c in (ref_reach or {}).items()},
    )


def pairs(found: Iterable[Loss]) -> list[tuple[str, str]]:
    return [(x.pair.action, x.pair.target) for x in found]


def unconfirmed(found: Iterable[Loss], grants: Iterable[Pair] = ()) -> list[tuple[str, str]]:
    """The losses the guard would block: those no grant covers."""
    granted = list(grants)
    return [(x.pair.action, x.pair.target) for x in found if not covered(granted, x.pair)]
