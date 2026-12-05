"""Snapshot a real directory.

Every file under the root is captured except `.git`. Git-ignored files are included on purpose:
they are often exactly the files git cannot restore. A file that is not captured (matched by an
exclude pattern, over the size cap, a symlink or unreadable) is *protected*: the guard treats any
change to it as needing a confirm, so leaving it out never makes it unguarded.
"""

from __future__ import annotations

import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path

from safe_actions.blobs import decode
from safe_actions.gitstate import GitState
from safe_actions.snapshot import Snapshot

DEFAULT_MAX_FILE_BYTES = 5 * 1024 * 1024


@dataclass(frozen=True)
class SnapshotConfig:
    """What to leave out of the snapshot.

    `exclude` patterns are matched against forward-slash paths relative to the root. A pattern
    ending in "/" names a directory at any depth (`node_modules/`); anything else is a glob
    matched against the whole path or the file name (`*.log`, `build/*.o`).
    """

    exclude: tuple[str, ...] = ()
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES


@dataclass(frozen=True)
class DirSnapshot:
    snapshot: Snapshot
    protected: frozenset[str]  # present on disk but not captured: unreadable, too big, symlink
    config: SnapshotConfig

    def is_protected(self, path: str) -> bool:
        """True if changes to `path` must always be confirmed, because its content is unknown."""
        return path in self.protected or is_excluded(path, self.config.exclude)


def is_excluded(path: str, patterns: tuple[str, ...]) -> bool:
    parts = path.split("/")
    for pat in patterns:
        if pat.endswith("/"):
            name = pat.rstrip("/")
            if "/" in name:
                if path.startswith(name + "/") or f"/{name}/" in f"/{path}":
                    return True
            elif name in parts[:-1]:
                return True
        elif fnmatch.fnmatchcase(path, pat) or fnmatch.fnmatchcase(parts[-1], pat):
            return True
    return False


def snapshot_directory(
    root: Path, config: SnapshotConfig | None = None, git: GitState | None = None
) -> DirSnapshot:
    """Capture `root`. `git` supplies what git can restore; without it nothing counts."""
    cfg = config or SnapshotConfig()
    files: dict[str, str] = {}
    protected: set[str] = set()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        rel_dir = here.relative_to(root).as_posix()
        prefix = "" if rel_dir == "." else rel_dir + "/"
        kept: list[str] = []
        for d in sorted(dirnames):
            if d == ".git":
                continue
            if (here / d).is_symlink():
                protected.add(prefix + d)  # a symlink to a directory: never followed
            elif not is_excluded(prefix + d + "/x", cfg.exclude):
                kept.append(d)
        dirnames[:] = kept
        for name in sorted(filenames):
            rel = prefix + name
            if name == ".git" or is_excluded(rel, cfg.exclude):
                continue
            path = here / name
            if path.is_symlink():
                protected.add(rel)
                continue
            try:
                if path.stat().st_size > cfg.max_file_bytes:
                    protected.add(rel)
                    continue
                files[rel] = decode(path.read_bytes())
            except OSError:
                protected.add(rel)
    if git is None:
        snap = Snapshot(files, {}, frozenset(), (), {}, {})
    else:
        snap = Snapshot(files, {}, frozenset(), (), {}, {}, git.reachable, git.object_format)
    return DirSnapshot(snap, frozenset(protected), cfg)
