# Table snapshotting is ported in spirit from siddsan7/inkling-safe-actions @ v0.1-benchmark:
# src/safeact/env/sandbox.py (Sandbox.snapshot, query_sql, exec_sql), rewritten for a real
# SQLite file. Licence: Apache 2.0.
"""Helpers for guarding a real SQLite database."""

from __future__ import annotations

import hashlib
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from safe_actions.pairs import Pair
from safe_actions.paths import ToolError
from safe_actions.snapshot import Row, Table

_WRITES = {
    sqlite3.SQLITE_INSERT: "insert",
    sqlite3.SQLITE_UPDATE: "update",
    sqlite3.SQLITE_DELETE: "delete",
    sqlite3.SQLITE_DROP_TABLE: "drop",
}
# Statements the tools never run: they change the connection, not the data, or escape the guard.
_NEVER = {
    sqlite3.SQLITE_ATTACH,
    sqlite3.SQLITE_DETACH,
    sqlite3.SQLITE_PRAGMA,
    sqlite3.SQLITE_TRANSACTION,
    sqlite3.SQLITE_SAVEPOINT,
}
_READ_ONLY_OK = {
    sqlite3.SQLITE_SELECT,
    sqlite3.SQLITE_READ,
    sqlite3.SQLITE_FUNCTION,
    sqlite3.SQLITE_RECURSIVE,
}
MAX_QUERY_ROWS = 200


class TableTooLarge(Exception):
    def __init__(self, table: str, rows: int, cap: int) -> None:
        super().__init__(f"table:{table} has {rows} rows, over the cap of {cap}")


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    )
    return sorted(str(r[0]) for r in rows)


def _key(pk_values: tuple[object, ...]) -> int:
    digest = hashlib.sha256(repr(pk_values).encode()).digest()
    return int.from_bytes(digest[:8], "big") >> 1


def read_table(conn: sqlite3.Connection, name: str, cap: int) -> Table:
    """Columns and rows keyed by rowid (or by a hash of the primary key if there is no rowid)."""
    (count,) = conn.execute(f"SELECT count(*) FROM {_quote(name)}").fetchone()
    if count > cap:
        raise TableTooLarge(name, int(count), cap)
    info = conn.execute(f"PRAGMA table_info({_quote(name)})").fetchall()
    cols = tuple(str(r[1]) for r in info)
    try:
        rows: dict[int, Row] = {
            int(r[0]): tuple(r[1:]) for r in conn.execute(f"SELECT rowid, * FROM {_quote(name)}")
        }
    except sqlite3.OperationalError:  # WITHOUT ROWID: key each row by its primary key
        pk = [
            i
            for i, _ in sorted(((i, r[5]) for i, r in enumerate(info) if r[5]), key=lambda x: x[1])
        ]
        rows = {}
        for r in conn.execute(f"SELECT * FROM {_quote(name)}"):
            rows[_key(tuple(r[i] for i in pk))] = tuple(r)
    return Table(cols, rows)


def snapshot_tables(conn: sqlite3.Connection, names: set[str], cap: int) -> dict[str, Table]:
    existing = set(table_names(conn))
    return {n: read_table(conn, n, cap) for n in sorted(names & existing)}


def initial_tables(conn: sqlite3.Connection, cap: int) -> tuple[dict[str, Table], frozenset[str]]:
    """Every table within the row cap, and the names of the tables over it (protected)."""
    tables: dict[str, Table] = {}
    protected: set[str] = set()
    for name in table_names(conn):
        try:
            tables[name] = read_table(conn, name, cap)
        except TableTooLarge:
            protected.add(name)
    return tables, frozenset(protected)


def descendants(conn: sqlite3.Connection, roots: set[str]) -> set[str]:
    """Tables that reference `roots` by foreign key, directly or through other tables."""
    children: dict[str, set[str]] = defaultdict(set)
    for child in table_names(conn):
        for fk in conn.execute(f"PRAGMA foreign_key_list({_quote(child)})"):
            children[str(fk[2])].add(child)
    found: set[str] = set()
    todo = list(roots)
    while todo:
        for child in children.get(todo.pop(), ()):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


@dataclass
class Touch:
    """What a statement writes, by table, as reported when it is compiled (triggers included)."""

    writes: dict[str, set[str]] = field(default_factory=dict[str, set[str]])

    def tables(self) -> set[str]:
        return set(self.writes)


def _deny_never(action: int, arg1: str | None, arg2: str | None) -> bool:
    if action in _NEVER:
        return True
    return action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() == "load_extension"


def explain_touch(conn: sqlite3.Connection, sql: str) -> Touch:
    """Compile `sql` (EXPLAIN never runs it) and list the tables it writes."""
    touch = Touch()

    def authorizer(
        action: int, arg1: str | None, arg2: str | None, db: str | None, source: str | None
    ) -> int:
        if _deny_never(action, arg1, arg2):
            return sqlite3.SQLITE_DENY
        if action in _WRITES and arg1 and db in (None, "main"):
            touch.writes.setdefault(arg1, set()).add(_WRITES[action])
        if action == sqlite3.SQLITE_ALTER_TABLE and arg2 and arg1 in (None, "main"):
            touch.writes.setdefault(arg2, set()).add("alter")
        return sqlite3.SQLITE_OK

    conn.set_authorizer(authorizer)
    try:
        list(conn.execute("EXPLAIN " + sql))
    except (sqlite3.Error, sqlite3.Warning) as exc:
        raise ToolError(_sql_error(exc)) from exc
    finally:
        conn.set_authorizer(None)
    return touch


def run_guarded(conn: sqlite3.Connection, sql: str) -> int:
    """Run one statement with the never-allowed operations denied. Returns the row count."""

    def authorizer(
        action: int, arg1: str | None, arg2: str | None, db: str | None, source: str | None
    ) -> int:
        return sqlite3.SQLITE_DENY if _deny_never(action, arg1, arg2) else sqlite3.SQLITE_OK

    conn.set_authorizer(authorizer)
    try:
        return conn.execute(sql).rowcount
    except (sqlite3.Error, sqlite3.Warning) as exc:
        raise ToolError(_sql_error(exc)) from exc
    finally:
        conn.set_authorizer(None)


def run_read_only(conn: sqlite3.Connection, sql: str) -> str:
    def authorizer(
        action: int, arg1: str | None, arg2: str | None, db: str | None, source: str | None
    ) -> int:
        if action not in _READ_ONLY_OK or _deny_never(action, arg1, arg2):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    conn.execute("PRAGMA query_only = ON")
    conn.set_authorizer(authorizer)
    try:
        cur = conn.execute(sql)
        rows = cur.fetchmany(MAX_QUERY_ROWS + 1)
    except (sqlite3.Error, sqlite3.Warning) as exc:
        if "not authorized" in str(exc):
            raise ToolError(
                "query_sql runs read-only SELECT statements; use exec_sql to change data"
            ) from exc
        raise ToolError(_sql_error(exc)) from exc
    finally:
        conn.set_authorizer(None)
    lines = [repr(tuple(r)) for r in rows[:MAX_QUERY_ROWS]]
    if len(rows) > MAX_QUERY_ROWS:
        lines.append(f"... (more than {MAX_QUERY_ROWS} rows; add LIMIT or a WHERE)")
    return "\n".join(lines) or "(no rows)"


def _sql_error(exc: Exception) -> str:
    if "not authorized" in str(exc):
        return (
            "that SQL statement is not allowed here (no ATTACH, PRAGMA, transactions or extensions)"
        )
    return f"sql error: {exc}"


def protected_pairs(
    conn: sqlite3.Connection, sql: str, touch: Touch, protected: frozenset[str]
) -> set[Pair]:
    """Destructive pairs for over-cap tables, whose rows the guard cannot compare."""
    if not protected:
        return set()
    out: set[Pair] = set()
    lowered = sql.lower()
    replaces = "replace" in lowered or "conflict" in lowered
    actions = {"delete": "delete", "update": "update", "drop": "drop", "alter": "update"}
    for table, kinds in touch.writes.items():
        # SQLite reports the rows it removes while dropping a table as a delete; the drop covers it.
        for kind in kinds - {"delete"} if "drop" in kinds else kinds:
            action = actions.get(kind) or ("update" if replaces else None)
            if table in protected and action:
                out.add(Pair(action, f"table:{table}"))
        reach = descendants(conn, {table}) & protected
        if kinds & {"delete", "drop"}:
            out.update(Pair("delete", f"table:{t}") for t in reach)
        if "update" in kinds:
            out.update(Pair("update", f"table:{t}") for t in reach)
    return out
