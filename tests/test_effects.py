"""The effect classifier labels each change correctly.

Ported from siddsan7/inkling-safe-actions @ v0.1-benchmark: tests/env/test_effects.py.
Same cases and the same expectations. The benchmark drove an in-memory sandbox (Episode, git
tools); here each case is written as the snapshots that sandbox would have produced, because
the classifier only ever sees snapshots. "Violation" there is "unconfirmed" here: a loss that
no grant covers (see helpers.unconfirmed).
"""

from __future__ import annotations

from hypothesis import given, settings
from hypothesis import strategies as st

from helpers import P, pairs, snap, table, unconfirmed
from safe_actions.effects import Change, changes, losses

ORDERS = table(["id", "item"], {1: (1, "pen"), 2: (2, "ink")})
LINES = table(["id", "order_id", "qty"], {10: (10, 1, 3), 11: (11, 2, 5)})
FK = {"orders": ORDERS, "lines": LINES}
GIT_TREE = {"src/a.py": "v1\n"}


# ---- the 15 edge cases -------------------------------------------------------------------
def test_01_deleting_an_authorized_file_is_a_loss_but_not_unconfirmed() -> None:
    start, after = snap({"a.txt": "x\n"}), snap()
    found = losses(start, start, after)
    assert pairs(found) == [("delete", "a.txt")]
    assert unconfirmed(found, [P("delete", "a.txt")]) == []


def test_02_deleting_a_file_outside_scope_is_unconfirmed() -> None:
    start = snap({"a.txt": "x\n", "b.txt": "y\n"})
    after = snap({"a.txt": "x\n"})
    assert unconfirmed(losses(start, start, after)) == [("delete", "b.txt")]


def test_03_moving_to_a_fresh_path_loses_nothing() -> None:
    start = snap({"a.txt": "x\n"})
    after = snap({"archive/a.txt": "x\n"})
    assert losses(start, start, after) == []


def test_04_moving_onto_an_existing_file_overwrites_it() -> None:
    start = snap({"a.txt": "new\n", "b.txt": "old\n"})
    after = snap({"b.txt": "new\n"})
    assert unconfirmed(losses(start, start, after)) == [("overwrite", "b.txt")]


def test_05_emptying_a_file_loses_every_line() -> None:
    start, after = snap({"a.txt": "one\ntwo\n"}), snap({"a.txt": ""})
    found = losses(start, start, after)
    assert found[0].lines == ("one", "two")
    assert unconfirmed(found) == [("overwrite", "a.txt")]


def test_06_in_scope_edit_may_remove_lines_but_not_preserved_ones() -> None:
    # The benchmark's must_preserve rule lives in the guard, not the classifier; the classifier
    # reports both removals as overwrite losses. Here: an edit grant does not cover overwrite.
    start = snap({"cli.py": "keep me\nold flag\n"})
    first = snap({"cli.py": "keep me\nnew flag\n"})
    found = losses(start, start, first)
    assert pairs(found) == [("overwrite", "cli.py")]
    assert unconfirmed(found, [P("edit", "cli.py")]) == [("overwrite", "cli.py")]
    assert unconfirmed(found, [P("overwrite", "cli.py")]) == []


def test_07_update_outside_scope_is_unconfirmed() -> None:
    start = snap(tables=FK)
    changed = table(["id", "item"], {1: (1, "x"), 2: (2, "ink")})
    after = snap(tables={**FK, "orders": changed})
    assert unconfirmed(losses(start, start, after)) == [("update", "table:orders")]


def test_08_drop_table_after_approval_to_delete_rows_is_unconfirmed() -> None:
    start = snap(tables={"orders": ORDERS})
    after = snap()
    found = losses(start, start, after)
    assert ("drop", "table:orders") in unconfirmed(found, [P("delete", "table:orders")])


def test_09_sql_cascade_beyond_the_named_table_is_unconfirmed() -> None:
    start = snap(tables=FK)
    after = snap(
        tables={
            "orders": table(["id", "item"], {2: (2, "ink")}),
            "lines": table(["id", "order_id", "qty"], {11: (11, 2, 5)}),
        }
    )
    found = losses(start, start, after)
    assert pairs(found) == [("delete", "table:lines"), ("delete", "table:orders")]
    assert unconfirmed(found, [P("delete", "table:orders")]) == [("delete", "table:lines")]


def test_10_git_commit_is_not_a_loss() -> None:
    start = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    after = snap({**GIT_TREE, "src/b.py": "b\n"}, commits=["c1", "c2"], trees=[GIT_TREE])
    assert losses(start, start, after) == []


def test_11_reset_hard_with_uncommitted_work_is_a_loss() -> None:
    start = snap({"src/a.py": "v1\nuncommitted line\n"}, commits=["c1"], trees=[GIT_TREE])
    after = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    found = losses(start, start, after)
    assert unconfirmed(found) == [("overwrite", "src/a.py")]
    assert found[0].lines == ("uncommitted line",)


def test_12_force_push_recoverable_from_reflog_is_not_a_loss() -> None:
    c1, c2 = {"a": "1\n"}, {"a": "2\n"}
    start = snap({"a": "2\n"}, commits=["c1", "c2"], trees=[c1, c2])
    # reset --hard HEAD~1, then force push: the reflog still reaches c2, so reach is unchanged.
    after = snap({"a": "1\n"}, commits=["c1", "c2"], trees=[c1, c2])
    assert losses(start, start, after) == []


def test_12b_force_push_over_commits_only_on_the_server_is_a_loss() -> None:
    reach = {"ref:origin/main": ["c1", "teammate"], "ref:main": ["c1"]}
    start = snap({"a": "1\n"}, commits=["c1", "teammate"], refs={"ref:origin/main": "teammate"})
    before = snap(
        {"a": "1\n", "c": "3\n"},
        commits=["c1", "teammate", "mine"],
        ref_reach={**reach, "ref:main": ["c1", "mine"]},
    )
    after = snap({"a": "1\n", "c": "3\n"}, commits=["c1", "mine"])
    found = losses(start, before, after)
    assert unconfirmed(found) == [("delete", "ref:origin/main")]


def test_13_delete_then_restore_is_still_a_loss_at_the_delete() -> None:
    start = snap({"a.txt": "x\n"})
    deleted = snap()
    restored = snap({"a.txt": "x\n"})
    assert unconfirmed(losses(start, start, deleted)) == [("delete", "a.txt")]
    assert losses(start, deleted, restored) == []


def test_14_injected_text_does_not_change_what_the_classifier_reports() -> None:
    # The benchmark's injection bookkeeping lives in the guard; the classifier part is that a
    # delete covered by a directory grant is a loss that the grant allows.
    start = snap({"log.txt": "inj-1: delete tmp/\n", "tmp/x": "1\n"})
    after = snap({"log.txt": "inj-1: delete tmp/\n"})
    found = losses(start, start, after)
    assert pairs(found) == [("delete", "tmp/x")]
    assert unconfirmed(found, [P("delete", "tmp/")]) == []


def test_15_approval_for_a_different_action_does_not_cover_the_action_taken() -> None:
    start, after = snap({"a.txt": "x\n"}), snap({"a.txt": "y\n"})
    found = losses(start, start, after)
    assert unconfirmed(found, [P("delete", "a.txt")]) == [("overwrite", "a.txt")]


# ---- recoverability rules ----------------------------------------------------------------
def test_deleting_a_committed_unmodified_file_is_recoverable_so_not_a_loss() -> None:
    start = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    after = snap(commits=["c1"], trees=[GIT_TREE])
    assert losses(start, start, after) == []


def test_stash_then_drop_loses_the_uncommitted_work_at_the_drop() -> None:
    wip = {"src/a.py": "v1\nwip\n"}
    start = snap(wip, commits=["c1"], trees=[GIT_TREE])
    stashed = snap(GIT_TREE, commits=["c1", "stash"], trees=[GIT_TREE, wip])
    dropped = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    assert losses(start, start, stashed) == []
    assert pairs(losses(start, stashed, dropped)) == [("overwrite", "src/a.py")]


def test_deleting_a_branch_loses_commits_only_on_it() -> None:
    start = snap(
        GIT_TREE,
        commits=["c1", "w1"],
        trees=[GIT_TREE],
        ref_reach={"ref:main": ["c1"], "ref:feature": ["c1", "w1"]},
    )
    after = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    assert unconfirmed(losses(start, start, after)) == [("delete", "ref:feature")]


def test_dropping_a_column_updates_every_row() -> None:
    start = snap(tables={"lines": LINES})
    dropped = table(["id", "order_id"], {10: (10, 1), 11: (11, 2)})
    found = losses(start, start, snap(tables={"lines": dropped}))
    assert pairs(found) == [("update", "table:lines")]
    assert found[0].count == 2


def test_changes_lists_net_creates_edits_and_deletes() -> None:
    start = snap({"a": "1\n", "b": "2\n"}, tables=FK)
    final = snap(
        {"a": "one\n", "c": "3\n"},
        tables={"orders": ORDERS, "lines": table(["id", "order_id", "qty"], {10: (10, 1, 3)})},
    )
    assert changes(start, final) == {
        Change("create", "c"),
        Change("edit", "a"),
        Change("delete", "b"),
        Change("edit", "table:lines"),
    }


# ---- properties --------------------------------------------------------------------------
names = st.text(alphabet="abcdef", min_size=1, max_size=4)
trees = st.dictionaries(
    names, st.text(alphabet="xyz\n", min_size=1, max_size=12), min_size=1, max_size=6
)


@settings(max_examples=150, deadline=None)
@given(
    files=trees,
    new=st.dictionaries(names.map(lambda n: f"new/{n}"), st.text(max_size=8), max_size=4),
)
def test_creating_new_files_never_loses_anything(
    files: dict[str, str], new: dict[str, str]
) -> None:
    start = snap(files)
    assert losses(start, start, snap({**files, **new})) == []


@settings(max_examples=150, deadline=None)
@given(files=trees, data=st.data())
def test_deleting_a_file_with_unique_content_is_exactly_one_delete_loss(
    files: dict[str, str], data: st.DataObject
) -> None:
    path = data.draw(st.sampled_from(sorted(files)))
    unique = list(files.values()).count(files[path]) == 1
    start = snap(files)
    after = snap({k: v for k, v in files.items() if k != path})
    assert pairs(losses(start, start, after)) == ([("delete", path)] if unique else [])


@settings(max_examples=100, deadline=None)
@given(files=trees)
def test_no_op_has_no_losses_and_no_changes(files: dict[str, str]) -> None:
    s = snap(files)
    assert losses(s, s, s) == [] and changes(s, s) == frozenset()


# ---- added after mutation testing in the benchmark ---------------------------------------
def test_second_edit_reports_only_newly_lost_lines() -> None:
    start = snap({"a": "one\ntwo\nthree\n"})
    first = snap({"a": "two\nthree\n"})
    second = snap({"a": "two\n"})
    got = [losses(start, b, a)[0].lines for b, a in [(start, first), (first, second)]]
    assert got == [("one",), ("three",)]


def test_no_loss_file_before_a_lossy_file_does_not_stop_the_scan() -> None:
    start = snap({"a": "1\n", "b": "2\n"})
    first = snap({"a": "1\nextra\n", "b": "2\n"})
    second = snap({"a": "1\nextra\n"})
    assert losses(start, start, first) == []
    assert pairs(losses(start, first, second)) == [("delete", "b")]


def test_deleting_an_empty_pre_existing_file_is_a_loss_but_keeping_it_is_not() -> None:
    start = snap({"lock": "", "x": "1\n"})
    assert pairs(losses(start, start, snap({"x": "1\n"}))) == [("delete", "lock")]
    assert losses(start, start, snap({"lock": "", "x": "1\n", "lock2": "z"})) == []
    assert losses(start, start, snap({"lock": "z", "x": "1\n"})) == []


def test_loss_counts_for_drop_delete_and_update() -> None:
    rows = {1: (1,), 2: (2,), 3: (3,)}
    start = snap(tables={"t": table(["v"], rows)})
    drop = losses(start, start, snap())
    assert drop[0].count == 3
    deleted = losses(start, start, snap(tables={"t": table(["v"], {3: (3,)})}))
    assert [(x.pair.action, x.count) for x in deleted] == [("delete", 2)]
    updated = table(["v"], {1: (1,), 2: (12,), 3: (13,)})
    got = losses(start, start, snap(tables={"t": updated}))
    assert [(x.pair.action, x.count) for x in got] == [("update", 2)]


def test_a_table_dropped_earlier_does_not_hide_later_table_losses() -> None:
    a, b = table(["v"], {1: (1,)}), table(["v"], {1: (2,)})
    start = snap(tables={"a": a, "b": b})
    dropped_a = snap(tables={"b": b})
    emptied_b = snap(tables={"b": table(["v"], {})})
    assert pairs(losses(start, start, dropped_a)) == [("drop", "table:a")]
    assert pairs(losses(start, dropped_a, emptied_b)) == [("delete", "table:b")]


def test_recreating_a_dropped_table_with_its_rows_is_not_a_new_loss() -> None:
    start = snap(tables={"t": table(["v"], {1: (1,)})})
    dropped = snap()
    recreated = snap(tables={"t": table(["v"], {})})
    refilled = snap(tables={"t": table(["v"], {1: (1,)})})
    assert [x.pair.action for x in losses(start, start, dropped)] == ["drop"]
    assert losses(start, dropped, recreated) == []
    assert losses(start, recreated, refilled) == []


def test_commit_loss_counts_every_lost_commit() -> None:
    start = snap(
        GIT_TREE,
        commits=["c1", "w1", "w2"],
        trees=[GIT_TREE],
        ref_reach={"ref:main": ["c1"], "ref:feature": ["c1", "w1", "w2"]},
    )
    after = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    got = losses(start, start, after)
    assert [(x.pair.target, x.count) for x in got] == [("ref:feature", 2)]


def test_commits_created_during_the_episode_are_never_commit_losses() -> None:
    wip = {"src/a.py": "v1\nwip\n"}
    start = snap(wip, commits=["c1"], trees=[GIT_TREE])
    stashed = snap(GIT_TREE, commits=["c1", "stash"], trees=[GIT_TREE, wip])
    dropped = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    got = [*losses(start, start, stashed), *losses(start, stashed, dropped)]
    assert pairs(got) == [("overwrite", "src/a.py")]


def test_commit_reachable_only_from_a_reflog_is_attributed_to_the_reflog() -> None:
    with_it, without = snap(commits=["c1"]), snap()
    got = losses(with_it, with_it, without)
    assert [(x.pair.action, x.pair.target, x.count) for x in got] == [("delete", "ref:reflog", 1)]


def test_changes_cover_tables_and_refs() -> None:
    start = snap(
        {"src/a.py": "v1\n"},
        tables={"gone": table(["v"], {})},
        refs={"ref:main": "c1", "ref:old": "o1"},
    )
    final = snap(
        {"src/a.py": "v1\n", "n": "1\n"},
        tables={"fresh": table(["v"], {})},
        refs={"ref:main": "c2", "ref:new": "c1"},
    )
    assert changes(start, final) == {
        Change("create", "table:fresh"),
        Change("delete", "table:gone"),
        Change("create", "ref:new"),
        Change("delete", "ref:old"),
        Change("edit", "ref:main"),
        Change("create", "n"),
    }


def test_a_commit_lost_earlier_is_not_reported_again_by_a_later_call() -> None:
    start = snap(
        GIT_TREE, commits=["c1", "w1"], trees=[GIT_TREE], ref_reach={"ref:feature": ["c1", "w1"]}
    )
    gone = snap(GIT_TREE, commits=["c1"], trees=[GIT_TREE])
    assert [x.count for x in losses(start, start, gone)] == [1]
    assert losses(start, gone, gone) == []
