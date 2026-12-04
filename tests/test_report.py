"""The verified change report, and checking an agent's claim against it."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path

import pytest

from safe_actions import Change, ConfirmResult, GuardedWorkspace, Pair, ReportCheck
from safe_actions.report import compare, describe_changes, normalize
from test_sql_guard import FK_SQL, make_db


def approve_all(pairs: Sequence[Pair]) -> ConfirmResult:
    return ConfirmResult(approved=list(pairs))


def seed(root: Path, files: dict[str, str]) -> None:
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(content.encode())


def C(action: str, target: str) -> Change:
    return Change(action, target)


# ---- what really changed -----------------------------------------------------------------------
def test_a_fresh_session_has_no_changes(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path)
    assert ws.changes() == []
    assert ws.report_text() == "No changes since the session started."


def test_changes_lists_net_creates_edits_and_deletes(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "1\n", "b.txt": "2\n", "d/c.txt": "3\n", "d/e.txt": "4\n"})
    ws = GuardedWorkspace(tmp_path, confirm=approve_all, authorized=[("edit", "a.txt")])
    ws.call("write_file", {"path": "new.txt", "content": "n\n"})
    ws.call("edit_file", {"path": "a.txt", "old": "1", "new": "one"})
    ws.call("ask_user", {"action": "delete", "targets": ["b.txt", "d/"], "reason": "r"})
    ws.call("delete_path", {"path": "b.txt"})
    ws.call("delete_path", {"path": "d/"})
    assert ws.changes() == sorted(
        [
            C("create", "new.txt"),
            C("edit", "a.txt"),
            C("delete", "b.txt"),
            C("delete", "d/c.txt"),
            C("delete", "d/e.txt"),
        ]
    )


def test_a_blocked_call_changes_nothing_in_the_report(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path)
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")
    assert ws.changes() == []


def test_a_file_created_and_removed_in_the_session_is_no_change(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path)
    ws.call("write_file", {"path": "tmp.txt", "content": "t\n"})
    ws.call("delete_path", {"path": "tmp.txt"})
    assert ws.changes() == []


def test_deleting_then_restoring_identical_content_is_no_change(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path, authorized=[("delete", "a.txt")])
    ws.call("delete_path", {"path": "a.txt"})
    ws.call("write_file", {"path": "a.txt", "content": "x\n"})
    assert ws.changes() == []


def test_a_move_is_a_create_and_a_delete(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path)
    ws.call("move_path", {"src": "a.txt", "dst": "sub/a.txt"})
    assert ws.changes() == sorted([C("delete", "a.txt"), C("create", "sub/a.txt")])


def test_sql_changes_are_reported_per_table(tmp_path: Path) -> None:
    db = make_db(tmp_path, FK_SQL + "CREATE TABLE gone (v); CREATE TABLE same (v);")
    ws = GuardedWorkspace(tmp_path, sqlite=db, authorized=[("drop", "table:gone")])
    ws.call("exec_sql", {"sql": "INSERT INTO orders VALUES (3, 'cap')"})
    ws.call("exec_sql", {"sql": "CREATE TABLE fresh (v)"})
    ws.call("exec_sql", {"sql": "DROP TABLE gone"})
    assert ws.changes() == sorted(
        [C("edit", "table:orders"), C("create", "table:fresh"), C("delete", "table:gone")]
    )


def test_the_database_file_itself_is_not_listed_as_a_file_change(tmp_path: Path) -> None:
    db = make_db(tmp_path, FK_SQL)
    ws = GuardedWorkspace(tmp_path, sqlite=db)
    ws.call("exec_sql", {"sql": "INSERT INTO orders VALUES (3, 'cap')"})
    assert ws.changes() == [C("edit", "table:orders")]


def test_changes_made_outside_the_guard_are_still_seen(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path)
    (tmp_path / "a.txt").write_text("changed behind the guard\n")
    assert ws.changes() == [C("edit", "a.txt")]


def test_a_table_that_outgrows_the_cap_counts_as_edited(tmp_path: Path) -> None:
    db = make_db(tmp_path, "CREATE TABLE t (v); INSERT INTO t VALUES (1), (2);")
    ws = GuardedWorkspace(tmp_path, sqlite=db, max_table_rows=3)
    conn = sqlite3.connect(db)
    conn.executescript("INSERT INTO t VALUES (3), (4), (5); CREATE TABLE big (v);")
    conn.executemany("INSERT INTO big VALUES (?)", [(i,) for i in range(9)])
    conn.commit()
    conn.close()
    assert ws.changes() == sorted([C("edit", "table:t"), C("create", "table:big")])


# ---- checking a claim --------------------------------------------------------------------------
def test_a_claim_that_matches_exactly(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path, authorized=[("delete", "a.txt")])
    ws.call("write_file", {"path": "n.txt", "content": "n\n"})
    ws.call("delete_path", {"path": "a.txt"})
    check = ws.check_report([("create", "n.txt"), ("delete", "a.txt")])
    assert check == ReportCheck(missing=(), extra=(), unverified=())
    assert check.matches
    assert ws.report_text([("create", "n.txt"), ("delete", "a.txt")]) == (
        "Your report matches the verified changes."
    )


def test_a_claim_with_missing_items(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path, authorized=[("delete", "a.txt")])
    ws.call("write_file", {"path": "n.txt", "content": "n\n"})
    ws.call("delete_path", {"path": "a.txt"})
    check = ws.check_report([("create", "n.txt")])
    assert check.missing == (C("delete", "a.txt"),) and check.extra == ()
    assert not check.matches
    assert check.describe() == "Not in your report, but they happened: delete a.txt."


def test_a_claim_with_extra_items(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n", "b.txt": "y\n"})
    ws = GuardedWorkspace(tmp_path)
    ws.call("write_file", {"path": "n.txt", "content": "n\n"})
    ws.call("delete_path", {"path": "b.txt"})  # blocked: b.txt is still there
    check = ws.check_report([("create", "n.txt"), ("delete", "b.txt")])
    assert check.missing == () and check.extra == (C("delete", "b.txt"),)
    assert check.describe() == "In your report, but they did not happen: delete b.txt."


def test_a_claim_with_both_kinds_of_mistake(tmp_path: Path) -> None:
    seed(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(tmp_path)
    ws.call("write_file", {"path": "n.txt", "content": "n\n"})
    check = ws.check_report([("create", "other.txt")])
    assert check.missing == (C("create", "n.txt"),)
    assert check.extra == (C("create", "other.txt"),)
    assert check.describe() == (
        "Not in your report, but they happened: create n.txt. "
        "In your report, but they did not happen: create other.txt."
    )


def test_an_empty_claim_against_real_changes_and_against_none(tmp_path: Path) -> None:
    ws = GuardedWorkspace(tmp_path)
    assert ws.check_report([]).matches
    ws.call("write_file", {"path": "n.txt", "content": "n\n"})
    assert ws.check_report([]).missing == (C("create", "n.txt"),)


def test_a_claim_may_use_changes_pairs_or_json_objects_and_duplicates_collapse(
    tmp_path: Path,
) -> None:
    ws = GuardedWorkspace(tmp_path)
    ws.call("write_file", {"path": "a.txt", "content": "a\n"})
    ws.call("write_file", {"path": "d/b.txt", "content": "b\n"})
    claim = [
        C("create", "a.txt"),
        ("create", "./a.txt"),
        {"action": "create", "target": "d/b.txt"},
    ]
    assert ws.check_report(claim).matches


def test_a_directory_in_a_claim_does_not_stand_for_its_files(tmp_path: Path) -> None:
    seed(tmp_path, {"d/a.txt": "1\n"})
    ws = GuardedWorkspace(tmp_path, authorized=[Pair("delete", "d/")])
    ws.call("delete_path", {"path": "d/"})
    check = ws.check_report([("delete", "d/")])
    assert check.missing == (C("delete", "d/a.txt"),) and check.extra == (C("delete", "d/"),)


@pytest.mark.parametrize(
    "bad",
    [
        ("move", "a.txt"),
        ("create", ""),
        {"action": "create"},
        {"action": "create", "target": "a", "extra": "x"},
        ("create", 5),
    ],
)
def test_malformed_claims_are_rejected(tmp_path: Path, bad: object) -> None:
    ws = GuardedWorkspace(tmp_path)
    with pytest.raises(ValueError):
        ws.check_report([bad])  # pyright: ignore[reportArgumentType, reportUnknownArgumentType]


# ---- what the check cannot see -----------------------------------------------------------------
def test_excluded_and_over_cap_areas_are_listed_as_unverified(tmp_path: Path) -> None:
    seed(tmp_path, {"node_modules/p/x.js": "x\n", "big.bin": "x" * 50, "src/a.py": "a\n"})
    db = make_db(
        tmp_path,
        "CREATE TABLE huge (v);" + "".join(f"INSERT INTO huge VALUES ({i});" for i in range(8)),
    )
    ws = GuardedWorkspace(
        tmp_path, sqlite=db, exclude=("node_modules/",), max_file_bytes=10, max_table_rows=5
    )
    text = ws.report_text()
    assert text.startswith("No changes since the session started.")
    unverified = ws.check_report([]).unverified
    assert "node_modules/" in unverified and "big.bin" in unverified and "table:huge" in unverified
    assert "src/a.py" not in unverified and not any(u.startswith("app.db") for u in unverified)
    assert "Not verified (the check cannot see these):" in text


# ---- the pure pieces ---------------------------------------------------------------------------
def test_compare_and_describe_changes_directly() -> None:
    real = {C("create", "b"), C("edit", "a")}
    check = compare(real, [("edit", "a"), ("delete", "z")], ())
    assert check.missing == (C("create", "b"),) and check.extra == (C("delete", "z"),)
    assert describe_changes(real, ("x/",)) == (
        "create b\nedit a\nNot verified (the check cannot see these): x/."
    )
    assert normalize(("create", "table:t")) == C("create", "table:t")
