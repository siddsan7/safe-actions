"""Real directories and real git: what counts as a loss and what git can restore."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from gitrepo import commit, git, init, write
from helpers import pairs
from safe_actions.blobs import blob_id, decode
from safe_actions.dirsnap import snapshot_directory
from safe_actions.effects import losses
from safe_actions.gitstate import GitState


def lost_after(repo: Path, mutate: object) -> list[tuple[str, str]]:
    """Snapshot `repo`, run `mutate`, snapshot again (re-reading git), return the losses."""
    start = snapshot_directory(repo, git=GitState.load(repo)).snapshot
    assert callable(mutate)
    mutate()
    after = snapshot_directory(repo, git=GitState.load(repo)).snapshot
    return pairs(losses(start, start, after))


def test_committed_file_deleted_is_not_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "hello\n")
    commit(repo)
    assert lost_after(repo, lambda: (repo / "a.txt").unlink()) == []


def test_uncommitted_file_deleted_is_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "kept.txt", "k\n")
    commit(repo)
    write(repo, "new.txt", "never committed\n")
    assert lost_after(repo, lambda: (repo / "new.txt").unlink()) == [("delete", "new.txt")]


def test_git_ignored_file_deleted_is_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, ".gitignore", "secret.env\n")
    write(repo, "secret.env", "TOKEN=1\n")
    commit(repo)
    assert lost_after(repo, lambda: (repo / "secret.env").unlink()) == [("delete", "secret.env")]


def test_content_stashed_is_not_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "v1\n")
    commit(repo)
    write(repo, "a.txt", "v1\nwork in progress\n")
    # The uncommitted edit disappears from the directory but lives on in the stash.
    assert lost_after(repo, lambda: git(repo, "stash", "-q")) == []


def test_content_only_on_another_branch_is_not_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "base.txt", "b\n")
    commit(repo)
    git(repo, "checkout", "-q", "-b", "other")
    write(repo, "feature.txt", "only on other\n")
    commit(repo)
    git(repo, "checkout", "-q", "main")
    write(repo, "feature.txt", "only on other\n")  # same bytes, untracked on main
    assert lost_after(repo, lambda: (repo / "feature.txt").unlink()) == []


def test_content_only_in_the_reflog_is_not_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "base.txt", "b\n")
    commit(repo)
    write(repo, "late.txt", "committed then reset away\n")
    commit(repo)
    # Resetting drops the commit from every branch; only the reflog still reaches it.
    assert lost_after(repo, lambda: git(repo, "reset", "-q", "--hard", "HEAD~1")) == []


def test_unreachable_content_is_a_loss_after_the_reflog_is_gone(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "base.txt", "b\n")
    commit(repo)
    write(repo, "late.txt", "gone for good\n")
    commit(repo)

    def forget() -> None:
        git(repo, "reset", "-q", "--hard", "HEAD~1")
        git(repo, "reflog", "expire", "--expire=now", "--all")

    assert lost_after(repo, forget) == [("delete", "late.txt")]


def test_edited_tracked_file_loses_only_the_uncommitted_lines(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "v1\n")
    commit(repo)
    write(repo, "a.txt", "v1\nuncommitted\n")
    start = snapshot_directory(repo, git=GitState.load(repo)).snapshot
    write(repo, "a.txt", "v1\n")
    after = snapshot_directory(repo, git=GitState.load(repo)).snapshot
    found = losses(start, start, after)
    assert pairs(found) == [("overwrite", "a.txt")]
    assert found[0].lines == ("uncommitted",)


def test_not_a_git_repository_nothing_is_recoverable(tmp_path: Path) -> None:
    root = tmp_path / "plain"
    write(root, "a.txt", "x\n")
    assert GitState.load(root) is None
    start = snapshot_directory(root).snapshot
    (root / "a.txt").unlink()
    after = snapshot_directory(root).snapshot
    assert pairs(losses(start, start, after)) == [("delete", "a.txt")]


def test_a_repo_without_commits_recovers_nothing(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "x\n")
    assert lost_after(repo, lambda: (repo / "a.txt").unlink()) == [("delete", "a.txt")]


def test_sha256_repository(tmp_path: Path) -> None:
    try:
        repo = init(tmp_path / "r", "sha256")
    except subprocess.CalledProcessError:  # pragma: no cover - git built without sha256
        pytest.skip("this git cannot make sha256 repositories")
    write(repo, "a.txt", "hello\n")
    write(repo, "b.txt", "untracked\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "c")
    state = GitState.load(repo)
    assert state is not None and state.object_format == "sha256"
    start = snapshot_directory(repo, git=state).snapshot
    (repo / "a.txt").unlink()
    (repo / "b.txt").unlink()
    after = snapshot_directory(repo, git=state).snapshot
    assert pairs(losses(start, start, after)) == [("delete", "b.txt")]


def test_works_from_a_subdirectory_of_the_repository(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "sub/a.txt", "x\n")
    commit(repo)
    sub = repo / "sub"
    state = GitState.load(sub)
    assert state is not None
    assert list(snapshot_directory(sub, git=state).snapshot.files) == ["a.txt"]


@pytest.mark.parametrize("fmt", ["sha1", "sha256"])
@pytest.mark.parametrize(
    "data", [b"", b"hello\n", b"crlf\r\nline\r\n", b"\xff\xfe\x00binary\x80", "héllo ✓\n".encode()]
)
def test_blob_id_matches_git_hash_object(tmp_path: Path, fmt: str, data: bytes) -> None:
    try:
        repo = init(tmp_path / "r", fmt)
    except subprocess.CalledProcessError:  # pragma: no cover - git built without sha256
        pytest.skip("this git cannot make sha256 repositories")
    write(repo, "f", data)
    assert blob_id(decode(data), fmt) == git(repo, "hash-object", "f").strip()


def test_state_goes_stale_when_a_commit_or_stash_changes_git(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "1\n")
    commit(repo)
    state = GitState.load(repo)
    assert state is not None and not state.is_stale(repo)
    write(repo, "a.txt", "2\n")
    assert not state.is_stale(repo)  # editing the working tree is not a git change
    commit(repo)
    assert state.is_stale(repo)
    fresh = GitState.load(repo)
    assert fresh is not None
    write(repo, "a.txt", "3\n")
    git(repo, "stash", "-q")
    assert fresh.is_stale(repo)


def test_content_only_reachable_from_a_tag_is_not_a_loss(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "base.txt", "b\n")
    commit(repo)
    git(repo, "checkout", "-q", "-b", "temp")
    write(repo, "tagged.txt", "kept by a tag\n")
    commit(repo)
    git(repo, "tag", "release")
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-q", "-D", "temp")
    git(repo, "reflog", "expire", "--expire=now", "--all")  # only the tag reaches it now
    write(repo, "tagged.txt", "kept by a tag\n")
    assert lost_after(repo, lambda: (repo / "tagged.txt").unlink()) == []


def test_stash_alone_protects_content_without_reflogs(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "v1\n")
    commit(repo)
    write(repo, "a.txt", "v1\nstashed work\n")
    start = snapshot_directory(repo, git=GitState.load(repo)).snapshot
    git(repo, "stash", "-q")
    git(repo, "reflog", "expire", "--expire=now", "--all")  # only refs/stash reaches it now
    after = snapshot_directory(repo, git=GitState.load(repo)).snapshot
    assert losses(start, start, after) == []
