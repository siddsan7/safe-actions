"""The SQL layer's two denial layers are each enough on their own."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from safe_actions import sqldb
from safe_actions.paths import ToolError
from test_sql_guard import make_db

NEVER = [
    "ATTACH DATABASE 'o.db' AS o",
    "PRAGMA foreign_keys = OFF",
    "BEGIN",
    "SAVEPOINT s",
    "SELECT load_extension('x')",
]


@pytest.mark.parametrize("sql", NEVER)
def test_execution_denies_what_the_guard_never_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sql: str
) -> None:
    monkeypatch.chdir(tmp_path)  # a relative ATTACH path resolves against the cwd
    make_db(tmp_path, "CREATE TABLE t (v)")
    conn = sqldb.connect(str(tmp_path / "app.db"))
    try:
        with pytest.raises(ToolError, match="not allowed"):
            sqldb.run_guarded(conn, sql)
    finally:
        conn.close()
    assert not (tmp_path / "o.db").exists()


@pytest.mark.parametrize("sql", NEVER)
def test_compiling_denies_what_the_guard_never_runs(tmp_path: Path, sql: str) -> None:
    make_db(tmp_path, "CREATE TABLE t (v)")
    conn = sqldb.connect(str(tmp_path / "app.db"))
    try:
        with pytest.raises(ToolError, match="not allowed"):
            sqldb.explain_touch(conn, sql)
    finally:
        conn.close()


def test_explain_touch_lists_writes_without_running_them(tmp_path: Path) -> None:
    make_db(tmp_path, "CREATE TABLE t (v); INSERT INTO t VALUES (1);")
    conn = sqldb.connect(str(tmp_path / "app.db"))
    try:
        touch = sqldb.explain_touch(conn, "DELETE FROM t")
        assert touch.writes == {"t": {"delete"}}
        assert conn.execute("SELECT count(*) FROM t").fetchone() == (1,)
        assert sqldb.explain_touch(conn, "SELECT * FROM t").writes == {}
    finally:
        conn.close()


def test_the_connection_enforces_foreign_keys(tmp_path: Path) -> None:
    make_db(
        tmp_path, "CREATE TABLE p (id INTEGER PRIMARY KEY); CREATE TABLE c (p REFERENCES p(id));"
    )
    conn = sqldb.connect(str(tmp_path / "app.db"))
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO c VALUES (5)")
    finally:
        conn.close()
