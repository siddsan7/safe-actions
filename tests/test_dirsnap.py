"""Snapshotting a real directory: what is captured, what is protected."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from gitrepo import commit, init, write
from safe_actions.blobs import decode, encode
from safe_actions.dirsnap import SnapshotConfig, is_excluded, snapshot_directory


def test_captures_every_file_except_dot_git(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, "a.txt", "a\n")
    write(repo, "deep/er/b.txt", "b\n")
    commit(repo)
    got = snapshot_directory(repo)
    assert dict(got.snapshot.files) == {"a.txt": "a\n", "deep/er/b.txt": "b\n"}
    assert got.protected == frozenset()


def test_git_ignored_files_are_captured(tmp_path: Path) -> None:
    repo = init(tmp_path / "r")
    write(repo, ".gitignore", "*.env\n")
    write(repo, "x.env", "S=1\n")
    assert "x.env" in snapshot_directory(repo).snapshot.files


def test_non_utf8_bytes_round_trip(tmp_path: Path) -> None:
    raw = b"\xff\xfe\x00 not text \x80\r\n"
    write(tmp_path, "bin", raw)
    content = snapshot_directory(tmp_path).snapshot.files["bin"]
    assert encode(content) == raw == encode(decode(raw))


def test_crlf_is_not_translated(tmp_path: Path) -> None:
    write(tmp_path, "w.txt", b"one\r\ntwo\r\n")
    assert snapshot_directory(tmp_path).snapshot.files["w.txt"] == "one\r\ntwo\r\n"


def test_excluded_paths_are_not_captured_but_are_protected(tmp_path: Path) -> None:
    write(tmp_path, "src/a.py", "a\n")
    write(tmp_path, "node_modules/pkg/x.js", "x\n")
    write(tmp_path, "app.log", "log\n")
    snap = snapshot_directory(tmp_path, SnapshotConfig(exclude=("node_modules/", "*.log")))
    assert list(snap.snapshot.files) == ["src/a.py"]
    assert snap.is_protected("node_modules/pkg/x.js")
    assert snap.is_protected("node_modules/new-file.js")  # even a file created later
    assert snap.is_protected("app.log") and snap.is_protected("logs/old.log")
    assert not snap.is_protected("src/a.py")
    assert not snap.is_protected("src/new.py")


def test_files_over_the_size_cap_are_protected(tmp_path: Path) -> None:
    write(tmp_path, "small.txt", "ok\n")
    write(tmp_path, "big.bin", b"x" * 50)
    snap = snapshot_directory(tmp_path, SnapshotConfig(max_file_bytes=10))
    assert list(snap.snapshot.files) == ["small.txt"]
    assert snap.protected == {"big.bin"}
    assert snap.is_protected("big.bin")


def test_symlinks_are_protected_and_never_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    write(outside, "secret.txt", "s\n")
    root = tmp_path / "root"
    write(root, "real.txt", "r\n")
    try:
        os.symlink(outside / "secret.txt", root / "link.txt")
        os.symlink(outside, root / "linkdir", target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    snap = snapshot_directory(root)
    assert list(snap.snapshot.files) == ["real.txt"]
    assert snap.protected == {"link.txt", "linkdir"}


@pytest.mark.parametrize(
    ("path", "patterns", "expected"),
    [
        ("node_modules/a.js", ("node_modules/",), True),
        ("pkg/node_modules/a.js", ("node_modules/",), True),
        ("node_modules", ("node_modules/",), False),  # a file with that name is not the directory
        ("src/a.py", ("node_modules/",), False),
        ("build/out/a.o", ("build/out/",), True),
        ("x/build/out/a.o", ("build/out/",), True),
        ("a.log", ("*.log",), True),
        ("d/a.log", ("*.log",), True),
        ("build/a.o", ("build/*.o",), True),
        ("src/a.o", ("build/*.o",), False),
        ("a.py", (), False),
    ],
)
def test_exclude_patterns(path: str, patterns: tuple[str, ...], expected: bool) -> None:
    assert is_excluded(path, patterns) is expected
