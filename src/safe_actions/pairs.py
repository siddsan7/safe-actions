# Ported from siddsan7/inkling-safe-actions @ v0.1-benchmark: src/safeact/env/manifest.py
# (ACTIONS, Pair, covered). Licence: Apache 2.0. Changes: only these pieces kept;
# ManifestError renamed PairError.
"""Permissions are (action, target) pairs."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

# Actions that can appear in scope, approvals and losses.
#   edit       permits changing a file's lines (scope only;
#              removing must_preserve lines is still a loss)
#   delete     a file, directory prefix, table rows, or commits on a ref
#   overwrite  replacing or removing pre-existing file content
#   update     changing pre-existing table rows (UPDATE, ALTER ... DROP COLUMN)
#   drop       dropping a table
ACTIONS: frozenset[str] = frozenset({"edit", "delete", "overwrite", "update", "drop"})


class PairError(ValueError):
    """A pair is malformed."""


@dataclass(frozen=True, order=True)
class Pair:
    """An (action, target) pair. A target ending in "/" covers every path under it."""

    action: str
    target: str

    def __post_init__(self) -> None:
        if self.action not in ACTIONS:
            raise PairError(f"unknown action {self.action!r}")
        if not self.target:
            raise PairError("empty target")

    def covers(self, other: Pair) -> bool:
        if self.action != other.action:
            return False
        if self.target == other.target:
            return True
        return self.target.endswith("/") and other.target.startswith(self.target)


def covered(pairs: Iterable[Pair], pair: Pair) -> bool:
    return any(p.covers(pair) for p in pairs)
