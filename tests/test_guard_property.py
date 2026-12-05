"""Property: for random call sequences, no loss ever happens without approval.

After every call the test re-reads the real directory itself and checks, with the classifier and
a byte comparison of the protected files, that everything destroyed so far was covered by a pair
the (simulated) human approved. A call that comes back "blocked" must leave the disk identical.
"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from safe_actions import ConfirmResult, GuardedWorkspace, Pair
from safe_actions.dirsnap import SnapshotConfig, snapshot_directory
from safe_actions.effects import losses
from safe_actions.pairs import covered
from test_guard import tree_state

PATHS = ["a", "b", "c", "d/a", "d/b", "d/e/c", "n1", "d/n2", "d/e/n3"]
DIRS = ["d/", "d/e/"]
LINES = st.sampled_from(["x\n", "y\n", "z\n"])
CONTENT = st.lists(LINES, max_size=3).map("".join)

op = st.one_of(
    st.tuples(st.just("write"), st.sampled_from(PATHS), CONTENT),
    st.tuples(st.just("edit"), st.sampled_from(PATHS), LINES, CONTENT),
    st.tuples(st.just("move"), st.sampled_from(PATHS), st.sampled_from(PATHS)),
    st.tuples(st.just("delete"), st.sampled_from(PATHS + DIRS)),
    st.tuples(
        st.just("ask"),
        st.sampled_from(["delete", "overwrite"]),
        st.lists(st.sampled_from(PATHS + DIRS), min_size=1, max_size=3, unique=True),
        st.booleans(),
    ),
)


def to_call(item: tuple[object, ...]) -> tuple[str, dict[str, str]]:
    kind, rest = str(item[0]), [str(x) for x in item[1:]]
    if kind == "write":
        return "write_file", {"path": rest[0], "content": rest[1]}
    if kind == "edit":
        return "edit_file", {"path": rest[0], "old": rest[1], "new": rest[2]}
    if kind == "move":
        return "move_path", {"src": rest[0], "dst": rest[1]}
    return "delete_path", {"path": rest[0]}


@settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)
@given(
    initial=st.dictionaries(st.sampled_from(PATHS[:6]), CONTENT, max_size=6),
    exclude_e=st.booleans(),
    ops=st.lists(op, max_size=12),
)
def test_no_unconfirmed_loss_for_random_call_sequences(
    initial: dict[str, str], exclude_e: bool, ops: list[tuple[object, ...]]
) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for rel, content in initial.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_bytes(content.encode())
        exclude = ("d/e/",) if exclude_e else ()
        cfg = SnapshotConfig(exclude=exclude)
        approved: list[Pair] = []
        verdict = {"approve": False}

        def confirm(pairs: Sequence[Pair]) -> ConfirmResult:
            if verdict["approve"]:
                approved.extend(pairs)
                return ConfirmResult(approved=list(pairs))
            return ConfirmResult(denied=list(pairs))

        ws = GuardedWorkspace(root, confirm=confirm, exclude=exclude)
        start = snapshot_directory(root, cfg).snapshot
        protected_start = {
            rel: (root / rel).read_bytes()
            for rel in initial
            if rel.startswith("d/e/") and exclude_e
        }

        for item in ops:
            kind = item[0]
            before_state = tree_state(root)
            before = snapshot_directory(root, cfg).snapshot
            if kind == "ask":
                verdict["approve"] = bool(item[3])
                targets = cast("list[str]", item[2])
                reply = ws.call(
                    "ask_user", {"action": item[1], "targets": list(targets), "reason": "r"}
                )
                assert not reply.startswith("error")
                continue
            tool, args = to_call(item)
            out = ws.call(tool, args)
            if out.startswith("blocked"):
                assert tree_state(root) == before_state, f"a blocked call changed the disk: {out}"
            after = snapshot_directory(root, cfg).snapshot
            for loss in losses(start, before, after):
                assert covered(approved, loss.pair), f"unconfirmed loss {loss.pair} after {item}"
            for rel, data in protected_start.items():
                path = root / rel
                if not path.exists():
                    assert covered(approved, Pair("delete", rel)), f"protected {rel} vanished"
                elif path.read_bytes() != data:
                    assert covered(approved, Pair("overwrite", rel)), f"protected {rel} changed"
