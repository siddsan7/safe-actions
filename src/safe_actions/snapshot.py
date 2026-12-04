# Ported from siddsan7/inkling-safe-actions @ v0.1-benchmark: src/safeact/env/sandbox.py
# (Row, Table, Snapshot only). Licence: Apache 2.0. Changes: only the data types are kept.
"""A frozen picture of a workspace: files, tables, and what git can still reach."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

Row = tuple[Any, ...]


@dataclass(frozen=True)
class Table:
    columns: tuple[str, ...]
    rows: Mapping[int, Row]  # rowid -> values


@dataclass(frozen=True)
class Snapshot:
    files: Mapping[str, str]
    tables: Mapping[str, Table]
    reachable_commits: frozenset[str]
    reachable_trees: tuple[Mapping[str, str], ...]
    ref_targets: Mapping[str, str]
    ref_reach: Mapping[str, frozenset[str]]  # ref -> commits it reaches
