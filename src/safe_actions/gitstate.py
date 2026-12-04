"""What git can still restore: the set of objects reachable from refs, reflogs and stashes.

Git is a source of recoverability only. This module reads git state; it never changes it.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

_SUPPORTED_FORMATS = ("sha1", "sha256")


@dataclass(frozen=True)
class GitState:
    """Object ids git can reach, plus the repository's hash format."""

    object_format: str
    reachable: frozenset[str]
    fingerprint: tuple[tuple[str, int, int], ...]

    @classmethod
    def load(cls, root: Path) -> GitState | None:
        """Read the state of the repository containing `root`, or None if there is none.

        None means "nothing counts as recoverable through git": a missing git program, a root
        outside any repository, an unreadable repository and an unknown hash format all give it.
        """
        git_dir = _git(root, "rev-parse", "--absolute-git-dir")
        if git_dir is None:
            return None
        fmt = _git(root, "rev-parse", "--show-object-format")
        object_format = fmt.decode().strip() if fmt is not None else "sha1"
        if object_format not in _SUPPORTED_FORMATS:
            return None
        listing = _git(root, "rev-list", "--objects", "--all", "--reflog")
        if listing is None:
            return None
        ids = frozenset(line.split(b" ", 1)[0].decode() for line in listing.splitlines() if line)
        return cls(object_format, ids, _fingerprint(Path(git_dir.decode().strip())))

    def is_stale(self, root: Path) -> bool:
        """True if refs or reflogs changed since this state was read (cheap: file stats only)."""
        git_dir = _git(root, "rev-parse", "--absolute-git-dir")
        if git_dir is None:
            return True
        return _fingerprint(Path(git_dir.decode().strip())) != self.fingerprint


def _git(root: Path, *args: str) -> bytes | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            check=False,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
        )
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def _stat(path: Path) -> tuple[str, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return (path.as_posix(), st.st_mtime_ns, st.st_size)


def _fingerprint(git_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """Stats of the files that change when refs, reflogs or stashes change."""
    paths = [git_dir / "HEAD", git_dir / "packed-refs", git_dir / "logs" / "HEAD"]
    for sub in ("refs", "logs"):
        for dirpath, _dirs, names in os.walk(git_dir / sub):
            paths.extend(Path(dirpath, n) for n in names)
    found = (_stat(p) for p in sorted(paths))
    return tuple(s for s in found if s is not None)
