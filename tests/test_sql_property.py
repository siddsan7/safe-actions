"""Property: for random SQL sequences, no row, table or column value is destroyed unapproved.

The oracle re-reads the database itself (not through the classifier) after every call and
requires that anything gone or changed from the session-start state is covered by a pair the
simulated human approved. A blocked statement must leave the file byte-identical.
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from safe_actions import ConfirmResult, GuardedWorkspace, Pair
from safe_actions.pairs import covered
from test_sql_guard import digest

SCRIPT = """
CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT);
CREATE TABLE lines (id INTEGER PRIMARY KEY, order_id INTEGER
    REFERENCES orders(id) ON DELETE CASCADE, qty INTEGER);
CREATE TABLE notes (id INTEGER PRIMARY KEY, order_id INTEGER
    REFERENCES orders(id) ON DELETE SET NULL, body TEXT);
CREATE TABLE audit (msg);
CREATE TABLE wr (k PRIMARY KEY, v) WITHOUT ROWID;
CREATE TRIGGER trg AFTER DELETE ON orders BEGIN
    INSERT INTO audit VALUES ('gone'); DELETE FROM wr WHERE k = 'a'; END;
INSERT INTO orders VALUES (1, 'pen'), (2, 'ink'), (3, 'cap');
INSERT INTO lines VALUES (10, 1, 3), (11, 2, 5), (12, 3, 1);
INSERT INTO notes VALUES (20, 1, 'n1'), (21, 2, 'n2');
INSERT INTO audit VALUES ('start');
INSERT INTO wr VALUES ('a', 1), ('b', 2);
"""
TABLES = ["orders", "lines", "notes", "audit", "wr"]
N = st.integers(1, 4)

statement = st.one_of(
    N.map(lambda n: f"DELETE FROM orders WHERE id = {n}"),
    N.map(lambda n: f"DELETE FROM lines WHERE id = {n + 9}"),
    N.map(lambda n: f"UPDATE orders SET item = 'v{n}' WHERE id = {n}"),
    N.map(lambda n: f"UPDATE lines SET qty = {n} WHERE order_id = {n}"),
    N.map(lambda n: f"INSERT INTO orders VALUES ({n + 10}, 'z')"),
    N.map(lambda n: f"INSERT OR REPLACE INTO orders VALUES ({n}, 'r')"),
    N.map(lambda n: f"INSERT OR REPLACE INTO wr VALUES ('a', {n})"),
    st.sampled_from(["a", "b"]).map(lambda k: f"DELETE FROM wr WHERE k = '{k}'"),
    N.map(lambda n: f"UPDATE wr SET v = {n}"),
    st.just("DELETE FROM audit"),
    st.just("DELETE FROM notes"),
    st.just("DELETE FROM orders"),
    st.sampled_from(TABLES).map(lambda t: f"DROP TABLE {t}"),
    st.just("ALTER TABLE orders ADD COLUMN extra"),
    st.just("ALTER TABLE audit RENAME TO audit2"),
    st.just("CREATE TABLE IF NOT EXISTS scratch (v)"),
    st.just("INSERT INTO scratch VALUES (1)"),
    st.just("DELETE FROM scratch"),
)
step = st.one_of(
    statement.map(lambda s: ("sql", s, True)),
    st.tuples(
        st.just("ask"),
        st.sampled_from(["delete", "update", "drop"]),
        st.lists(st.sampled_from(TABLES), min_size=1, max_size=3, unique=True),
        st.booleans(),
    ),
)

Rows = dict[object, dict[str, object]]


def read_state(db: Path) -> dict[str, Rows]:
    """table -> key -> {column: value}, keyed by rowid, or by the primary key if WITHOUT ROWID."""
    conn = sqlite3.connect(db)
    try:
        out: dict[str, Rows] = {}
        names = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        for (name,) in names:
            cols = [c[1] for c in conn.execute(f'PRAGMA table_info("{name}")')]
            try:
                cur = conn.execute(f'SELECT rowid, * FROM "{name}"')
                out[name] = {r[0]: dict(zip(cols, r[1:], strict=True)) for r in cur}
            except sqlite3.OperationalError:
                cur = conn.execute(f'SELECT * FROM "{name}"')
                out[name] = {r[0]: dict(zip(cols, r, strict=True)) for r in cur}
        return out
    finally:
        conn.close()


@settings(
    max_examples=60,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(steps=st.lists(step, max_size=10))
def test_no_unconfirmed_sql_loss_for_random_statement_sequences(
    steps: list[tuple[object, ...]],
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        db = root / "app.db"
        conn = sqlite3.connect(db)
        conn.executescript(SCRIPT)
        conn.commit()
        conn.close()
        approved: list[Pair] = []
        verdict = {"approve": False}

        def confirm(pairs: Sequence[Pair]) -> ConfirmResult:
            if verdict["approve"]:
                approved.extend(pairs)
                return ConfirmResult(approved=list(pairs))
            return ConfirmResult(denied=list(pairs))

        ws = GuardedWorkspace(root, sqlite="app.db", confirm=confirm)
        start = read_state(db)

        for item in steps:
            if item[0] == "ask":
                verdict["approve"] = bool(item[3])
                tables = [f"table:{t}" for t in cast("list[str]", item[2])]
                reply = ws.call("ask_user", {"action": item[1], "targets": tables, "reason": "r"})
                assert not reply.startswith("error")
                continue
            before_bytes = digest(db)
            out = ws.call("exec_sql", {"sql": item[1]})
            if out.startswith("blocked"):
                assert digest(db) == before_bytes, f"blocked statement changed the file: {out}"
            now = read_state(db)
            for table, rows in start.items():
                if table not in now:
                    assert covered(approved, Pair("drop", f"table:{table}")), (table, item)
                    continue
                for key, old in rows.items():
                    new = now[table].get(key)
                    if new is None:
                        assert covered(approved, Pair("delete", f"table:{table}")), (table, item)
                    elif any(new[c] != v for c, v in old.items()):
                        assert covered(approved, Pair("update", f"table:{table}")), (table, item)
