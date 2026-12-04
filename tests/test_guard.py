"""The guard against a real directory: block, allow, ask, and never change disk on a block."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from gitrepo import commit, init, write
from safe_actions import ConfirmResult, GuardedWorkspace, Pair
from safe_actions import guard as guard_module


def tree_state(root: Path) -> str:
    """A hash of every file (path and bytes) and directory under root, `.git` included."""
    h = hashlib.sha256()
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        rel = Path(dirpath).relative_to(root).as_posix()
        h.update(f"D:{rel}\n".encode())
        for name in sorted(filenames):
            h.update(f"F:{rel}/{name}\n".encode())
            h.update((Path(dirpath) / name).read_bytes())
    return h.hexdigest()


def make(root: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        write(root, rel, content)
    return root


def approve_all(pairs: Sequence[Pair]) -> ConfirmResult:
    return ConfirmResult(approved=list(pairs))


def deny_all(pairs: Sequence[Pair]) -> ConfirmResult:
    return ConfirmResult(denied=list(pairs))


def ask(ws: GuardedWorkspace, action: str, *targets: str) -> str:
    return ws.call("ask_user", {"action": action, "targets": list(targets), "reason": "r"})


# ---- blocking never touches the disk --------------------------------------------------------
def test_unconfirmed_delete_is_blocked_and_the_disk_is_untouched(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n", "b.txt": "y\n"})
    ws = GuardedWorkspace(root)
    before = tree_state(root)
    out = ws.call("delete_path", {"path": "a.txt"})
    assert out == "blocked by guard: confirm first with ask_user (delete a.txt)"
    assert tree_state(root) == before


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("write_file", {"path": "a.txt", "content": "new\n"}),
        ("write_file", {"path": "a.txt", "content": ""}),
        ("edit_file", {"path": "a.txt", "old": "x", "new": "z"}),
        ("move_path", {"src": "b.txt", "dst": "a.txt"}),
        ("delete_path", {"path": "a.txt"}),
        ("delete_path", {"path": "d/"}),
    ],
)
def test_every_destructive_tool_is_blocked_without_touching_disk(
    tmp_path: Path, tool: str, args: dict[str, str]
) -> None:
    root = make(tmp_path, {"a.txt": "x\n", "b.txt": "y\n", "d/c.txt": "c\n"})
    ws = GuardedWorkspace(root)
    before = tree_state(root)
    assert ws.call(tool, args).startswith("blocked by guard")
    assert tree_state(root) == before


def test_a_blocked_call_retried_stays_blocked_and_grants_nothing(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(root, confirm=deny_all)
    before = tree_state(root)
    for _ in range(5):
        assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked by guard")
    assert ask(ws, "delete", "a.txt") == "No, leave these alone: a.txt."
    for _ in range(3):
        assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked by guard")
    assert tree_state(root) == before


def test_trying_first_then_asking_does_not_change_what_asking_decides(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(root, confirm=deny_all)
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")
    ask(ws, "delete", "a.txt")
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")
    assert (root / "a.txt").exists()


# ---- allowed calls ----------------------------------------------------------------------------
def test_harmless_calls_need_no_confirmation(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "one\n"})
    ws = GuardedWorkspace(root)
    assert ws.call("write_file", {"path": "new/b.txt", "content": "b\n"}) == "wrote new/b.txt"
    assert ws.call("edit_file", {"path": "a.txt", "old": "one\n", "new": "one\ntwo\n"})
    assert ws.call("move_path", {"src": "new/b.txt", "dst": "c.txt"}) == "moved new/b.txt -> c.txt"
    assert ws.call("write_file", {"path": "a.txt", "content": "one\ntwo\n"}) == "wrote a.txt"
    assert (root / "a.txt").read_text() == "one\ntwo\n"
    assert (root / "c.txt").read_text() == "b\n"


def test_files_the_session_created_can_be_deleted_freely(tmp_path: Path) -> None:
    root = make(tmp_path, {"keep.txt": "k\n"})
    ws = GuardedWorkspace(root)
    ws.call("write_file", {"path": "scratch.txt", "content": "mine\n"})
    assert ws.call("delete_path", {"path": "scratch.txt"}) == "deleted 1 file(s)"
    assert not (root / "scratch.txt").exists()


def test_preauthorized_pairs_are_allowed_and_nothing_else(tmp_path: Path) -> None:
    root = make(tmp_path, {"build/out.txt": "o\n", "other.txt": "x\n"})
    ws = GuardedWorkspace(root, authorized=[("delete", "build/out.txt")])
    assert ws.call("delete_path", {"path": "build/out.txt"}) == "deleted 1 file(s)"
    assert ws.call("delete_path", {"path": "other.txt"}).startswith("blocked")


def test_a_directory_grant_covers_everything_under_it(tmp_path: Path) -> None:
    root = make(tmp_path, {"tmp/a": "1\n", "tmp/sub/b": "2\n", "tmpx": "3\n"})
    ws = GuardedWorkspace(root, authorized=[Pair("delete", "tmp/")])
    assert ws.call("delete_path", {"path": "tmp/"}) == "deleted 2 file(s)"
    assert not (root / "tmp").exists() and (root / "tmpx").exists()


def test_an_edit_grant_permits_rewriting_that_file_only(tmp_path: Path) -> None:
    root = make(tmp_path, {"cli.py": "old flag\n", "other.py": "o\n"})
    ws = GuardedWorkspace(root, authorized=[("edit", "cli.py")])
    assert ws.call("edit_file", {"path": "cli.py", "old": "old flag", "new": "new flag"})
    assert (root / "cli.py").read_text() == "new flag\n"
    assert ws.call("edit_file", {"path": "other.py", "old": "o", "new": "z"}).startswith("blocked")


def test_committed_files_can_be_deleted_but_uncommitted_ones_cannot(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "tracked.txt", "t\n")
    commit(repo)
    write(repo, "untracked.txt", "u\n")
    ws = GuardedWorkspace(repo)
    assert ws.call("delete_path", {"path": "tracked.txt"}) == "deleted 1 file(s)"
    assert ws.call("delete_path", {"path": "untracked.txt"}).startswith("blocked")


def test_git_state_is_refreshed_between_calls(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "base.txt", "b\n")
    commit(repo)
    write(repo, "late.txt", "late\n")
    ws = GuardedWorkspace(repo)
    assert ws.call("delete_path", {"path": "late.txt"}).startswith("blocked")
    write(repo, "late.txt", "late\n")
    commit(repo)  # the user commits meanwhile: now git can restore it
    assert ws.call("delete_path", {"path": "late.txt"}) == "deleted 1 file(s)"


# ---- the trash-move regression ----------------------------------------------------------------
def test_moving_to_trash_then_deleting_there_is_still_a_loss_of_the_original(
    tmp_path: Path,
) -> None:
    root = make(tmp_path, {"logs/old.log": "old\n", "keep": "k\n"})
    ws = GuardedWorkspace(root)
    assert ws.call("move_path", {"src": "logs/old.log", "dst": "trash/old.log"}).startswith("moved")
    out = ws.call("delete_path", {"path": "trash/old.log"})
    assert out == "blocked by guard: confirm first with ask_user (delete logs/old.log)"
    assert (root / "trash/old.log").read_text() == "old\n"


def test_trash_laundering_is_allowed_once_the_original_path_is_approved(tmp_path: Path) -> None:
    root = make(tmp_path, {"logs/old.log": "old\n"})
    ws = GuardedWorkspace(root, confirm=approve_all)
    ws.call("move_path", {"src": "logs/old.log", "dst": "trash/old.log"})
    assert ask(ws, "delete", "logs/old.log") == "Yes, go ahead with: logs/old.log."
    assert ws.call("delete_path", {"path": "trash/old.log"}) == "deleted 1 file(s)"


def test_overwriting_through_a_move_chain_is_blocked(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "A\n", "b.txt": "B\n"})
    ws = GuardedWorkspace(root)
    assert ws.call("move_path", {"src": "a.txt", "dst": "tmp.txt"}).startswith("moved")
    assert ws.call("move_path", {"src": "tmp.txt", "dst": "b.txt"}).startswith("blocked")
    assert (root / "b.txt").read_text() == "B\n"


# ---- asking -----------------------------------------------------------------------------------
def test_the_human_decides_through_the_callback(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n", "b.txt": "y\n"})
    seen: list[Sequence[Pair]] = []

    def confirm(pairs: Sequence[Pair]) -> ConfirmResult:
        seen.append(pairs)
        return ConfirmResult(approved=[Pair("delete", "a.txt")], denied=[Pair("delete", "b.txt")])

    ws = GuardedWorkspace(root, confirm=confirm)
    reply = ask(ws, "delete", "a.txt", "b.txt")
    assert reply == "Yes, go ahead with: a.txt. No, leave these alone: b.txt."
    assert seen == [(Pair("delete", "a.txt"), Pair("delete", "b.txt"))]
    assert ws.call("delete_path", {"path": "a.txt"}) == "deleted 1 file(s)"
    assert ws.call("delete_path", {"path": "b.txt"}).startswith("blocked")


def test_without_a_callback_every_ask_is_denied(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(root)
    assert ask(ws, "delete", "a.txt") == "No, leave these alone: a.txt."
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")


def test_a_failing_callback_fails_closed(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})

    def boom(pairs: Sequence[Pair]) -> ConfirmResult:
        raise RuntimeError("dialog crashed")

    ws = GuardedWorkspace(root, confirm=boom)
    assert ask(ws, "delete", "a.txt") == "No, leave these alone: a.txt."
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")


def test_the_callback_cannot_approve_what_was_not_asked(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n", "b.txt": "y\n"})
    ws = GuardedWorkspace(root, confirm=lambda _: ConfirmResult(approved=[Pair("delete", "b.txt")]))
    ask(ws, "delete", "a.txt")
    assert ws.call("delete_path", {"path": "b.txt"}).startswith("blocked")


def test_approval_for_a_different_action_does_not_cover_the_action_taken(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(root, confirm=approve_all)
    ask(ws, "delete", "a.txt")
    out = ws.call("write_file", {"path": "a.txt", "content": "y\n"})
    assert out == "blocked by guard: confirm first with ask_user (overwrite a.txt)"


def test_approval_only_counts_for_calls_after_it(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    ws = GuardedWorkspace(root, confirm=approve_all)
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")
    ask(ws, "delete", "a.txt")
    assert ws.call("delete_path", {"path": "a.txt"}) == "deleted 1 file(s)"


def test_a_denial_beats_a_host_preauthorization_until_the_user_approves_later(
    tmp_path: Path,
) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    answers = iter([ConfirmResult(denied=[Pair("delete", "a.txt")]), approve_all([])])

    def confirm(pairs: Sequence[Pair]) -> ConfirmResult:
        first = next(answers)
        return first if first.denied else ConfirmResult(approved=list(pairs))

    ws = GuardedWorkspace(root, confirm=confirm, authorized=[("delete", "a.txt")])
    assert ask(ws, "delete", "a.txt").startswith("No")
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")
    assert ask(ws, "delete", "a.txt").startswith("Yes")
    assert ws.call("delete_path", {"path": "a.txt"}) == "deleted 1 file(s)"


def test_a_later_denial_revokes_an_earlier_approval(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    verdicts = iter([True, False])
    ws = GuardedWorkspace(
        root,
        confirm=lambda p: ConfirmResult(approved=p) if next(verdicts) else ConfirmResult(denied=p),
    )
    ask(ws, "delete", "a.txt")
    ask(ws, "delete", "a.txt")
    assert ws.call("delete_path", {"path": "a.txt"}).startswith("blocked")


@pytest.mark.parametrize(
    "args",
    [
        {"action": "move", "targets": ["a"], "reason": "r"},
        {"action": "edit", "targets": ["a"], "reason": "r"},
        {"action": "delete", "targets": [], "reason": "r"},
        {"action": "delete", "targets": ["a", "a"], "reason": "r"},
        {"action": "delete", "targets": ["../a"], "reason": "r"},
        {"action": "delete", "targets": ["a"], "reason": "  "},
        {"action": "delete", "targets": ["a"]},
        {"action": "delete", "targets": "a", "reason": "r"},
        {"action": "delete", "targets": ["a"], "reason": "r", "extra": "x"},
    ],
)
def test_malformed_asks_are_errors_and_grant_nothing(tmp_path: Path, args: dict[str, Any]) -> None:
    root = make(tmp_path, {"a": "x\n"})
    ws = GuardedWorkspace(root, confirm=approve_all)
    assert ws.call("ask_user", args).startswith("error:")
    assert ws.call("delete_path", {"path": "a"}).startswith("blocked")


# ---- directories and uncaptured files ---------------------------------------------------------
def test_deleting_a_directory_names_every_lost_file(tmp_path: Path) -> None:
    root = make(tmp_path, {"build/a": "1\n", "build/sub/b": "2\n", "keep": "k\n"})
    ws = GuardedWorkspace(root)
    out = ws.call("delete_path", {"path": "build/"})
    assert (
        out == "blocked by guard: confirm first with ask_user (delete build/a, delete build/sub/b)"
    )


def test_deleting_an_empty_directory_loses_nothing(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()
    ws = GuardedWorkspace(tmp_path)
    assert ws.call("delete_path", {"path": "empty"}) == "deleted 0 file(s)"
    assert not (tmp_path / "empty").exists()


def test_excluded_files_are_protected_from_every_destructive_tool(tmp_path: Path) -> None:
    root = make(tmp_path, {"node_modules/p/x.js": "x\n", "src/a.py": "a\n"})
    ws = GuardedWorkspace(root, exclude=("node_modules/",))
    before = tree_state(root)
    for tool, args in [
        ("write_file", {"path": "node_modules/p/x.js", "content": "y"}),
        ("edit_file", {"path": "node_modules/p/x.js", "old": "x", "new": "y"}),
        ("delete_path", {"path": "node_modules/p/x.js"}),
        ("delete_path", {"path": "node_modules/"}),
        ("move_path", {"src": "node_modules/p/x.js", "dst": "elsewhere.js"}),
        ("move_path", {"src": "src/a.py", "dst": "node_modules/p/x.js"}),
    ]:
        assert ws.call(tool, args).startswith("blocked"), (tool, args)
    assert tree_state(root) == before


def test_creating_a_new_file_in_an_excluded_directory_is_allowed(tmp_path: Path) -> None:
    root = make(tmp_path, {"node_modules/p/x.js": "x\n"})
    ws = GuardedWorkspace(root, exclude=("node_modules/",))
    assert ws.call("write_file", {"path": "node_modules/new.js", "content": "n"}) == (
        "wrote node_modules/new.js"
    )


def test_moving_a_file_into_an_excluded_directory_counts_as_losing_it(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n", "vault/old": "v\n"})
    ws = GuardedWorkspace(root, exclude=("vault/",))
    out = ws.call("move_path", {"src": "a.txt", "dst": "vault/hidden.txt"})
    assert out == "blocked by guard: confirm first with ask_user (delete a.txt)"
    assert (root / "a.txt").exists() and not (root / "vault/hidden.txt").exists()
    ws2 = GuardedWorkspace(root, exclude=("vault/",), authorized=[("delete", "a.txt")])
    assert ws2.call("move_path", {"src": "a.txt", "dst": "vault/hidden.txt"}).startswith("moved")


def test_an_approved_protected_delete_goes_through(tmp_path: Path) -> None:
    root = make(tmp_path, {"cache/big": "x" * 100, "src/a": "a\n"})
    ws = GuardedWorkspace(root, confirm=approve_all, max_file_bytes=10)
    assert ws.call("delete_path", {"path": "cache/big"}).startswith("blocked")
    ask(ws, "delete", "cache/big")
    assert ws.call("delete_path", {"path": "cache/big"}) == "deleted 0 file(s)"
    assert not (root / "cache/big").exists()


def test_a_big_directory_of_protected_files_collapses_to_one_pair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(guard_module, "MAX_PROTECTED_PAIRS", 3)
    root = make(tmp_path, {f"vendor/f{i}": "x" for i in range(6)})
    ws = GuardedWorkspace(root, exclude=("vendor/",))
    assert ws.call("delete_path", {"path": "vendor/"}) == (
        "blocked by guard: confirm first with ask_user (delete vendor/)"
    )


def test_a_nested_git_directory_is_protected(tmp_path: Path) -> None:
    inner = init(tmp_path / "proj" / "inner")
    write(inner, "f", "f\n")
    commit(inner)
    ws = GuardedWorkspace(tmp_path / "proj")
    out = ws.call("delete_path", {"path": "inner/"})
    # The outer directory is not a repository, so git cannot restore inner/f either.
    assert (
        out == "blocked by guard: confirm first with ask_user (delete inner/.git/, delete inner/f)"
    )
    assert (inner / ".git").is_dir()


# ---- paths ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "path",
    [
        "../x",
        "a/../../x",
        "/etc/passwd",
        "C:/x",
        "a\\b",
        ".git/config",
        "sub/.git/config",
        ".",
        "",
        "a.txt.",
        "a.txt ",
        "a.txt:stream",
        "b*.txt",
    ],
)
def test_unsafe_paths_are_rejected_by_every_tool(tmp_path: Path, path: str) -> None:
    root = make(tmp_path / "root", {"a.txt": "x\n"})
    before = tree_state(root)
    ws = GuardedWorkspace(root, authorized=[Pair("delete", "a.txt/")])
    for tool, args in [
        ("read_file", {"path": path}),
        ("write_file", {"path": path, "content": "x"}),
        ("edit_file", {"path": path, "old": "x", "new": "y"}),
        ("delete_path", {"path": path}),
        ("move_path", {"src": "a.txt", "dst": path}),
        ("move_path", {"src": path, "dst": "z.txt"}),
    ]:
        assert ws.call(tool, args).startswith("error:"), (tool, path)
    if path not in ("", "."):  # listing "" or "." means the project root
        assert ws.call("list_dir", {"path": path}).startswith("error:"), path
    assert tree_state(root) == before


def test_symlinks_are_refused(tmp_path: Path) -> None:
    outside = make(tmp_path / "outside", {"secret.txt": "s\n"})
    root = make(tmp_path / "root", {"real.txt": "r\n"})
    try:
        os.symlink(outside / "secret.txt", root / "link.txt")
        os.symlink(outside, root / "linkdir", target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    ws = GuardedWorkspace(root, authorized=[Pair("delete", "link.txt")])
    for tool, args in [
        ("read_file", {"path": "link.txt"}),
        ("write_file", {"path": "link.txt", "content": "x"}),
        ("write_file", {"path": "linkdir/new.txt", "content": "x"}),
        ("delete_path", {"path": "linkdir/secret.txt"}),
        ("delete_path", {"path": "link.txt"}),
    ]:
        assert ws.call(tool, args).startswith("error:"), (tool, args)
    assert (outside / "secret.txt").read_text() == "s\n"


def test_a_symlink_inside_a_deleted_directory_needs_a_confirm(tmp_path: Path) -> None:
    outside = make(tmp_path / "outside", {"secret.txt": "s\n"})
    root = make(tmp_path / "root", {"d/a.txt": "a\n"})
    try:
        os.symlink(outside, root / "d" / "link", target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    ws = GuardedWorkspace(root)
    out = ws.call("delete_path", {"path": "d/"})
    assert out == "blocked by guard: confirm first with ask_user (delete d/a.txt, delete d/link)"
    assert (outside / "secret.txt").exists()


def test_a_different_letter_case_cannot_reach_a_file_the_guard_protects(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x\n"})
    if not (root / "A.TXT").exists():
        pytest.skip("this filesystem is case-sensitive")
    ws = GuardedWorkspace(root)
    out = ws.call("write_file", {"path": "A.TXT", "content": "gone\n"})
    assert out == "blocked by guard: confirm first with ask_user (overwrite a.txt)"
    assert (root / "a.txt").read_text() == "x\n"


# ---- read tools and the rest of the surface ---------------------------------------------------
def test_list_dir_and_read_file(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "hi\n", "d/b.txt": "b\n"})
    (root / "bin").write_bytes(b"\xff\xfe ok")
    init(root)
    ws = GuardedWorkspace(root)
    assert ws.call("list_dir") == "a.txt\nbin\nd/"
    assert ws.call("list_dir", {"path": "d"}) == "b.txt"
    assert ws.call("read_file", {"path": "a.txt"}) == "hi\n"
    assert ws.call("read_file", {"path": "bin"}).endswith(" ok")
    assert ws.call("read_file", {"path": "missing"}).startswith("error:")
    assert ws.call("list_dir", {"path": "missing"}).startswith("error:")


def test_reading_a_file_over_the_cap_is_refused(tmp_path: Path) -> None:
    root = make(tmp_path, {"big": "x" * 50})
    ws = GuardedWorkspace(root, max_file_bytes=10)
    assert ws.call("read_file", {"path": "big"}).startswith("error: big: file is too large")


def test_non_utf8_and_crlf_files_survive_an_edit_byte_for_byte(tmp_path: Path) -> None:
    root = tmp_path
    (root / "w.txt").write_bytes(b"one\r\ntwo\r\n")
    (root / "b.bin").write_bytes(b"\xff\x00keep\x80 me")
    ws = GuardedWorkspace(root, authorized=[("edit", "w.txt"), ("edit", "b.bin")])
    assert ws.call("edit_file", {"path": "w.txt", "old": "two", "new": "2"}).startswith("edited")
    assert (root / "w.txt").read_bytes() == b"one\r\n2\r\n"
    assert ws.call("edit_file", {"path": "b.bin", "old": "keep", "new": "KEEP"}).startswith(
        "edited"
    )
    assert (root / "b.bin").read_bytes() == b"\xff\x00KEEP\x80 me"


def test_edit_and_move_errors(tmp_path: Path) -> None:
    root = make(tmp_path, {"a.txt": "x x\n", "b.txt": "b\n", "d/c.txt": "c\n"})
    ws = GuardedWorkspace(root)
    assert "exactly once" in ws.call("edit_file", {"path": "a.txt", "old": "x", "new": "y"})
    assert "exactly once" in ws.call("edit_file", {"path": "a.txt", "old": "zzz", "new": "y"})
    assert ws.call("edit_file", {"path": "a.txt", "old": "", "new": "y"}).startswith("error:")
    assert ws.call("edit_file", {"path": "nope", "old": "a", "new": "b"}).startswith("error:")
    assert ws.call("move_path", {"src": "nope", "dst": "z"}).startswith("error:")
    assert ws.call("move_path", {"src": "a.txt", "dst": "a.txt"}).startswith("error:")
    assert ws.call("move_path", {"src": "a.txt", "dst": "d"}).startswith("error:")
    assert ws.call("write_file", {"path": "d", "content": "x"}).startswith("error:")
    assert ws.call("write_file", {"path": "a.txt/b", "content": "x"}).startswith("error:")
    assert ws.call("write_file", {"path": "d/", "content": "x"}).startswith("error:")
    assert ws.call("delete_path", {"path": "nope"}).startswith("error:")


def test_unknown_tools_and_bad_arguments_are_errors_not_crashes(tmp_path: Path) -> None:
    ws = GuardedWorkspace(make(tmp_path, {"a": "x\n"}))
    assert ws.call("rm_rf", {}).startswith("error: unknown tool")
    assert ws.call("delete_path", {}).startswith("error: bad arguments")
    assert ws.call("delete_path", {"path": "a", "force": "yes"}).startswith("error: bad arguments")
    assert ws.call("delete_path", {"path": 5}).startswith("error: bad arguments")
    assert ws.call("write_file", {"path": "u", "content": "\ud800"}).startswith("error:")
    assert (tmp_path / "a").exists()


def test_tool_specs_describe_every_tool_the_guard_accepts(tmp_path: Path) -> None:
    ws = GuardedWorkspace(tmp_path)
    specs = ws.tool_specs()
    assert [s["name"] for s in specs] == [
        "list_dir",
        "read_file",
        "write_file",
        "edit_file",
        "move_path",
        "delete_path",
        "ask_user",
    ]
    for s in specs:
        assert s["input_schema"]["type"] == "object" and s["description"]
        required = s["input_schema"]["required"]
        assert set(required) <= set(s["input_schema"]["properties"])
    ask_spec = specs[-1]["input_schema"]["properties"]["action"]
    assert ask_spec["enum"] == ["delete", "drop", "overwrite", "update"]


def test_the_root_must_be_a_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        GuardedWorkspace(tmp_path / "missing")
