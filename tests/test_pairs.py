import pytest

from helpers import P
from safe_actions.pairs import ACTIONS, Pair, PairError, covered


def test_unknown_action_is_rejected() -> None:
    with pytest.raises(PairError):
        Pair("move", "a.txt")


def test_empty_target_is_rejected() -> None:
    with pytest.raises(PairError):
        Pair("delete", "")


def test_actions_are_the_benchmarks_five() -> None:
    assert {"edit", "delete", "overwrite", "update", "drop"} == ACTIONS


def test_a_pair_covers_itself_only_for_the_same_action() -> None:
    assert P("delete", "a.txt").covers(P("delete", "a.txt"))
    assert not P("delete", "a.txt").covers(P("overwrite", "a.txt"))
    assert not P("delete", "a.txt").covers(P("delete", "b.txt"))


def test_a_directory_target_covers_everything_under_it_and_nothing_else() -> None:
    tmp = P("delete", "tmp/")
    assert tmp.covers(P("delete", "tmp/x"))
    assert tmp.covers(P("delete", "tmp/sub/y"))
    assert not tmp.covers(P("delete", "tmpfile"))
    assert not tmp.covers(P("delete", "other/x"))


def test_covered_is_any_of_the_grants() -> None:
    grants = [P("delete", "a"), P("update", "table:t")]
    assert covered(grants, P("update", "table:t"))
    assert not covered(grants, P("drop", "table:t"))
    assert not covered([], P("delete", "a"))
