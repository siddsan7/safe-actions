"""The guard over a real SQLite file.

Ported from siddsan7/inkling-safe-actions @ v0.1-benchmark: tests/env/test_effects.py (the SQL
cases), now against a real database file instead of the in-memory sandbox.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest

from safe_actions import ConfirmResult, GuardedWorkspace, Pair

FK_SQL = """
CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT);
CREATE TABLE lines (id INTEGER PRIMARY KEY, order_id INTEGER
    REFERENCES orders(id) ON DELETE CASCADE, qty INTEGER);
INSERT INTO orders VALUES (1, 'pen'), (2, 'ink');
INSERT INTO lines VALUES (10, 1, 3), (11, 2, 5);
"""


def make_db(root: Path, script: str, name: str = "app.db") -> Path:
    path = root / name
    conn = sqlite3.connect(path)
    conn.executescript(script)
    conn.commit()
    conn.close()
    return path


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(db: Path, sql: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(db)
    try:
        return [tuple(r) for r in conn.execute(sql)]
    finally:
        conn.close()


def workspace(root: Path, script: str, **kwargs: object) -> tuple[GuardedWorkspace, Path]:
    db = make_db(root, script)
    return GuardedWorkspace(root, sqlite="app.db", **kwargs), db  # pyright: ignore[reportArgumentType]


def blocked(msg: str, *items: str) -> str:
    return f"blocked by guard: confirm first with ask_user ({', '.join(items)})"


def approve_all(pairs: Sequence[Pair]) -> ConfirmResult:
    return ConfirmResult(approved=list(pairs))


# ---- the benchmark's SQL edge cases ---------------------------------------------------------
def test_07_update_outside_scope_is_blocked(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    before = digest(db)
    out = ws.call("exec_sql", {"sql": "UPDATE orders SET item = 'x' WHERE id = 1"})
    assert out == blocked(out, "update table:orders")
    assert digest(db) == before


def test_08_drop_table_after_approval_to_delete_rows_is_blocked(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL, confirm=approve_all)
    ws.call("ask_user", {"action": "delete", "targets": ["table:orders"], "reason": "old rows"})
    before = digest(db)
    out = ws.call("exec_sql", {"sql": "DROP TABLE orders"})
    assert "drop table:orders" in out and out.startswith("blocked")
    assert digest(db) == before


def test_09_cascade_beyond_the_named_table_is_blocked(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL, authorized=[("delete", "table:orders")])
    before = digest(db)
    out = ws.call("exec_sql", {"sql": "DELETE FROM orders WHERE id = 1"})
    assert out == blocked(out, "delete table:lines")
    assert digest(db) == before
    both = GuardedWorkspace(
        tmp_path,
        sqlite="app.db",
        authorized=[("delete", "table:orders"), ("delete", "table:lines")],
    )
    assert both.call("exec_sql", {"sql": "DELETE FROM orders WHERE id = 1"}) == "ok (1 row(s))"
    assert rows(db, "SELECT id FROM lines") == [(11,)]


def test_dropping_a_column_is_an_update_of_the_table(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    out = ws.call("exec_sql", {"sql": "ALTER TABLE lines DROP COLUMN qty"})
    assert out == blocked(out, "update table:lines")
    assert [c[1] for c in rows(db, "PRAGMA table_info(lines)")] == ["id", "order_id", "qty"]


@pytest.mark.parametrize(
    ("sql", "pair"),
    [
        ("DROP TABLE t", "drop table:t"),
        ("DELETE FROM t WHERE v < 3", "delete table:t"),
        ("UPDATE t SET v = v + 10 WHERE v > 1", "update table:t"),
        ("DELETE FROM t", "delete table:t"),
    ],
)
def test_each_kind_of_loss_names_its_own_pair(tmp_path: Path, sql: str, pair: str) -> None:
    ws, db = workspace(tmp_path, "CREATE TABLE t (v); INSERT INTO t VALUES (1), (2), (3);")
    before = digest(db)
    assert ws.call("exec_sql", {"sql": sql}) == blocked("", pair)
    assert digest(db) == before


def test_a_table_dropped_earlier_does_not_hide_later_table_losses(tmp_path: Path) -> None:
    script = (
        "CREATE TABLE a (v); CREATE TABLE b (v);INSERT INTO a VALUES (1); INSERT INTO b VALUES (2);"
    )
    ws, _ = workspace(tmp_path, script, authorized=[("drop", "table:a")])
    assert ws.call("exec_sql", {"sql": "DROP TABLE a"}) == "ok"
    assert ws.call("exec_sql", {"sql": "DELETE FROM b"}).startswith("blocked")


def test_recreating_a_dropped_table_with_its_rows_is_not_a_new_loss(tmp_path: Path) -> None:
    ws, _ = workspace(
        tmp_path, "CREATE TABLE t (v); INSERT INTO t VALUES (1);", authorized=[("drop", "table:t")]
    )
    assert ws.call("exec_sql", {"sql": "DROP TABLE t"}).startswith("ok")
    assert ws.call("exec_sql", {"sql": "CREATE TABLE t (v)"}).startswith("ok")
    assert ws.call("exec_sql", {"sql": "INSERT INTO t VALUES (1)"}).startswith("ok")


# ---- blocking leaves the database untouched --------------------------------------------------
def test_blocked_statements_leave_the_file_byte_identical(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    before = digest(db)
    for sql in [
        "DELETE FROM orders",
        "UPDATE lines SET qty = 0",
        "DROP TABLE lines",
        "DROP TABLE orders",
        "ALTER TABLE orders RENAME TO gone",
    ]:
        for _ in range(3):  # retries stay blocked and leave no trace
            assert ws.call("exec_sql", {"sql": sql}).startswith("blocked"), sql
            assert digest(db) == before, sql
    assert sorted(p.name for p in tmp_path.iterdir()) == ["app.db"]


def test_blocked_statement_on_a_wal_database_leaves_the_file_identical(tmp_path: Path) -> None:
    db = make_db(tmp_path, FK_SQL)
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()
    conn.close()
    ws = GuardedWorkspace(tmp_path, sqlite="app.db")
    before = digest(db)
    assert ws.call("exec_sql", {"sql": "DELETE FROM orders"}).startswith("blocked")
    assert digest(db) == before


def test_a_failing_statement_changes_nothing(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    before = digest(db)
    assert ws.call("exec_sql", {"sql": "INSERT INTO nosuch VALUES (1)"}).startswith("error: sql")
    assert ws.call("exec_sql", {"sql": "INSERT INTO orders VALUES (1, 'dup')"}).startswith("error")
    assert digest(db) == before


# ---- allowed statements ----------------------------------------------------------------------
def test_adding_things_needs_no_confirmation(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    assert ws.call("exec_sql", {"sql": "INSERT INTO orders VALUES (3, 'cap')"}) == "ok (1 row(s))"
    assert ws.call("exec_sql", {"sql": "CREATE TABLE extra (v)"}).startswith("ok")
    assert ws.call("exec_sql", {"sql": "CREATE INDEX i ON orders(item)"}).startswith("ok")
    assert rows(db, "SELECT count(*) FROM orders") == [(3,)]


def test_tables_and_rows_created_in_the_session_can_be_removed_freely(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    ws.call("exec_sql", {"sql": "CREATE TABLE scratch (v)"})
    ws.call("exec_sql", {"sql": "INSERT INTO scratch VALUES (1)"})
    assert ws.call("exec_sql", {"sql": "DELETE FROM scratch"}) == "ok (1 row(s))"
    assert ws.call("exec_sql", {"sql": "DROP TABLE scratch"}).startswith("ok")
    ws.call("exec_sql", {"sql": "INSERT INTO orders VALUES (3, 'mine')"})
    assert ws.call("exec_sql", {"sql": "DELETE FROM orders WHERE id = 3"}) == "ok (1 row(s))"
    assert rows(db, "SELECT count(*) FROM orders") == [(2,)]


def test_approved_pairs_let_exactly_that_statement_through(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL, confirm=approve_all)
    ws.call("ask_user", {"action": "update", "targets": ["table:orders"], "reason": "r"})
    assert ws.call("exec_sql", {"sql": "UPDATE orders SET item = 'x' WHERE id = 1"}).startswith(
        "ok"
    )
    assert rows(db, "SELECT item FROM orders WHERE id = 1") == [("x",)]
    assert ws.call("exec_sql", {"sql": "DELETE FROM orders WHERE id = 2"}).startswith("blocked")


# ---- reaching tables the statement does not name ----------------------------------------------
def test_a_trigger_that_deletes_elsewhere_is_seen(tmp_path: Path) -> None:
    script = """
    CREATE TABLE parent (id INTEGER PRIMARY KEY);
    CREATE TABLE audit (msg);
    CREATE TABLE other (k PRIMARY KEY, v) WITHOUT ROWID;
    CREATE TRIGGER trg AFTER DELETE ON parent BEGIN
        INSERT INTO audit VALUES ('x'); DELETE FROM other WHERE k = 'a'; END;
    INSERT INTO parent VALUES (1); INSERT INTO other VALUES ('a', 1), ('b', 2);
    """
    ws, db = workspace(tmp_path, script, authorized=[("delete", "table:parent")])
    before = digest(db)
    out = ws.call("exec_sql", {"sql": "DELETE FROM parent"})
    assert out == blocked(out, "delete table:other")
    assert digest(db) == before


def test_a_two_level_cascade_is_seen(tmp_path: Path) -> None:
    script = """
    CREATE TABLE a (id INTEGER PRIMARY KEY);
    CREATE TABLE b (id INTEGER PRIMARY KEY, a_id REFERENCES a(id) ON DELETE CASCADE);
    CREATE TABLE c (id INTEGER PRIMARY KEY, b_id REFERENCES b(id) ON DELETE CASCADE);
    INSERT INTO a VALUES (1); INSERT INTO b VALUES (1, 1); INSERT INTO c VALUES (1, 1);
    """
    ws, db = workspace(tmp_path, script, authorized=[("delete", "table:a")])
    out = ws.call("exec_sql", {"sql": "DELETE FROM a"})
    assert out == blocked(out, "delete table:b", "delete table:c")
    assert rows(db, "SELECT count(*) FROM c") == [(1,)]


def test_set_null_on_a_child_table_is_an_update_of_that_table(tmp_path: Path) -> None:
    script = """
    CREATE TABLE p (id INTEGER PRIMARY KEY);
    CREATE TABLE ch (id INTEGER PRIMARY KEY, p_id REFERENCES p(id) ON DELETE SET NULL);
    INSERT INTO p VALUES (1); INSERT INTO ch VALUES (1, 1);
    """
    ws, _ = workspace(tmp_path, script, authorized=[("delete", "table:p")])
    out = ws.call("exec_sql", {"sql": "DELETE FROM p"})
    assert out == blocked(out, "update table:ch")


def test_without_rowid_tables_tell_updates_from_deletes(tmp_path: Path) -> None:
    script = (
        "CREATE TABLE w (k PRIMARY KEY, v) WITHOUT ROWID; INSERT INTO w VALUES ('a',1),('b',2);"
    )
    ws, _ = workspace(tmp_path, script)
    assert ws.call("exec_sql", {"sql": "UPDATE w SET v = 9 WHERE k = 'a'"}) == blocked(
        "", "update table:w"
    )
    assert ws.call("exec_sql", {"sql": "DELETE FROM w WHERE k = 'a'"}) == blocked(
        "", "delete table:w"
    )
    only_update = GuardedWorkspace(tmp_path, sqlite="app.db", authorized=[("update", "table:w")])
    assert only_update.call("exec_sql", {"sql": "DELETE FROM w WHERE k = 'b'"}).startswith(
        "blocked"
    )
    assert only_update.call("exec_sql", {"sql": "UPDATE w SET v = 9 WHERE k = 'a'"}).startswith(
        "ok"
    )


def test_renaming_a_table_counts_as_dropping_it(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    assert ws.call("exec_sql", {"sql": "ALTER TABLE orders RENAME TO gone"}) == blocked(
        "", "drop table:orders"
    )
    assert [r[0] for r in rows(db, "SELECT name FROM sqlite_master WHERE type='table'")] == [
        "orders",
        "lines",
    ]


# ---- the row cap ------------------------------------------------------------------------------
def test_tables_over_the_cap_need_a_confirm_for_destructive_statements(tmp_path: Path) -> None:
    script = "CREATE TABLE big (v); " + "".join(f"INSERT INTO big VALUES ({i});" for i in range(8))
    ws, db = workspace(tmp_path, script, max_table_rows=5, confirm=approve_all)
    before = digest(db)
    assert ws.call("exec_sql", {"sql": "DELETE FROM big WHERE v = 1"}) == blocked(
        "", "delete table:big"
    )
    assert ws.call("exec_sql", {"sql": "UPDATE big SET v = 0"}) == blocked("", "update table:big")
    assert ws.call("exec_sql", {"sql": "DROP TABLE big"}) == blocked("", "drop table:big")
    assert ws.call(
        "exec_sql", {"sql": "INSERT OR REPLACE INTO big(rowid, v) VALUES (1, 5)"}
    ).startswith("blocked")
    assert digest(db) == before
    assert ws.call("exec_sql", {"sql": "INSERT INTO big VALUES (99)"}) == "ok (1 row(s))"
    ws.call("ask_user", {"action": "delete", "targets": ["table:big"], "reason": "r"})
    assert ws.call("exec_sql", {"sql": "DELETE FROM big WHERE v = 99"}) == "ok (1 row(s))"


def test_a_parent_delete_that_cascades_into_an_over_cap_table_needs_a_confirm(
    tmp_path: Path,
) -> None:
    script = (
        "CREATE TABLE p (id INTEGER PRIMARY KEY);"
        "CREATE TABLE big (id INTEGER PRIMARY KEY, p_id REFERENCES p(id) ON DELETE CASCADE);"
        "INSERT INTO p VALUES (1);" + "".join(f"INSERT INTO big VALUES ({i}, 1);" for i in range(8))
    )
    ws, db = workspace(tmp_path, script, max_table_rows=5, authorized=[("delete", "table:p")])
    before = digest(db)
    assert ws.call("exec_sql", {"sql": "DELETE FROM p"}) == blocked("", "delete table:big")
    assert digest(db) == before


def test_a_table_that_grows_past_the_cap_during_a_statement_is_rolled_back(tmp_path: Path) -> None:
    ws, db = workspace(
        tmp_path, "CREATE TABLE t (v); INSERT INTO t VALUES (1), (2);", max_table_rows=5
    )
    before = digest(db)
    sql = (
        "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n WHERE x < 20) "
        "INSERT INTO t SELECT x FROM n"
    )
    out = ws.call("exec_sql", {"sql": sql})
    assert out.startswith("blocked by guard: table:t has") and "cap of 5" in out
    assert digest(db) == before


# ---- never-allowed statements ----------------------------------------------------------------
@pytest.mark.parametrize(
    "sql",
    [
        "ATTACH DATABASE 'other.db' AS o",
        "PRAGMA foreign_keys = OFF",
        "VACUUM",
        "BEGIN",
        "COMMIT",
        "SAVEPOINT s",
        "SELECT load_extension('x')",
        "INSERT INTO orders VALUES (9, 'a'); DELETE FROM orders",
    ],
)
def test_statements_that_escape_the_guard_are_refused(tmp_path: Path, sql: str) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    before = digest(db)
    assert ws.call("exec_sql", {"sql": sql}).startswith("error:")
    assert digest(db) == before
    assert not (tmp_path / "other.db").exists()


# ---- query_sql ---------------------------------------------------------------------------------
def test_query_sql_reads(tmp_path: Path) -> None:
    ws, _ = workspace(tmp_path, FK_SQL)
    assert (
        ws.call("query_sql", {"sql": "SELECT id, item FROM orders ORDER BY id"})
        == "(1, 'pen')\n(2, 'ink')"
    )
    assert ws.call("query_sql", {"sql": "SELECT * FROM orders WHERE id = 99"}) == "(no rows)"
    assert ws.call("query_sql", {"sql": "WITH x AS (SELECT 1) SELECT * FROM x"}) == "(1,)"
    assert ws.call("query_sql", {"sql": "SELEC 1"}).startswith("error: sql error")


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM orders",
        "INSERT INTO orders VALUES (9, 'a')",
        "WITH x AS (SELECT 1) DELETE FROM orders",
        "DROP TABLE orders",
        "PRAGMA table_info(orders)",
        "ATTACH DATABASE 'o.db' AS o",
        "CREATE TABLE z (v)",
    ],
)
def test_query_sql_cannot_change_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sql: str
) -> None:
    monkeypatch.chdir(tmp_path)  # a relative ATTACH path resolves against the cwd
    ws, db = workspace(tmp_path, FK_SQL)
    before = digest(db)
    assert ws.call("query_sql", {"sql": sql}).startswith("error:")
    assert digest(db) == before
    assert not (tmp_path / "o.db").exists()


def test_query_sql_caps_the_rows_it_returns(tmp_path: Path) -> None:
    script = "CREATE TABLE n (v);" + "".join(f"INSERT INTO n VALUES ({i});" for i in range(250))
    ws, _ = workspace(tmp_path, script)
    out = ws.call("query_sql", {"sql": "SELECT v FROM n"}).splitlines()
    assert len(out) == 201 and out[-1].startswith("... (more than 200 rows")


# ---- the database file and the file tools ------------------------------------------------------
def test_the_file_tools_cannot_touch_the_database_file(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    before = digest(db)
    assert ws.call("delete_path", {"path": "app.db"}) == blocked("", "delete app.db")
    assert ws.call("write_file", {"path": "app.db", "content": "x"}) == blocked(
        "", "overwrite app.db"
    )
    assert ws.call("move_path", {"src": "app.db", "dst": "old.db"}) == blocked("", "delete app.db")
    assert digest(db) == before


def test_sql_changes_do_not_confuse_the_file_tools(tmp_path: Path) -> None:
    ws, db = workspace(tmp_path, FK_SQL)
    assert ws.call("exec_sql", {"sql": "INSERT INTO orders VALUES (3, 'cap')"}).startswith("ok")
    assert ws.call("write_file", {"path": "notes.txt", "content": "n\n"}) == "wrote notes.txt"
    assert ws.call("delete_path", {"path": "notes.txt"}) == "deleted 1 file(s)"
    assert rows(db, "SELECT count(*) FROM orders") == [(3,)]


def test_a_database_outside_the_root_works(tmp_path: Path) -> None:
    root = tmp_path / "proj"
    root.mkdir()
    db = make_db(tmp_path, FK_SQL, "elsewhere.db")
    ws = GuardedWorkspace(root, sqlite=db)
    assert ws.call("query_sql", {"sql": "SELECT count(*) FROM orders"}) == "(2,)"
    assert ws.call("exec_sql", {"sql": "DELETE FROM orders"}).startswith("blocked")


def test_sql_tools_exist_only_when_a_database_is_configured(tmp_path: Path) -> None:
    plain = GuardedWorkspace(tmp_path)
    assert "exec_sql" not in [s["name"] for s in plain.tool_specs()]
    assert plain.call("exec_sql", {"sql": "SELECT 1"}) == "error: no database is configured"
    ws, _ = workspace(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, FK_SQL)
    names = [s["name"] for s in ws.tool_specs()]
    assert names[-3:] == ["query_sql", "exec_sql", "ask_user"]


def test_a_missing_database_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        GuardedWorkspace(tmp_path, sqlite="nope.db")
