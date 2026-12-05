# norm_path is ported from siddsan7/inkling-safe-actions @ v0.1-benchmark:
# src/safeact/env/sandbox.py. Licence: Apache 2.0. Changes: ToolError lives here; a `.git`
# component is rejected at any depth; names Windows would alias are rejected (see below).
"""Path rules for the file tools: relative, inside the root, no `.git`, no aliases, no symlinks."""

from __future__ import annotations

import os
import posixpath
from pathlib import Path

_BAD_CHARS = frozenset('<>:"|?*') | {chr(i) for i in range(32)}


class ToolError(RuntimeError):
    """A tool call was rejected; the message is shown to the model."""


def norm_path(path: str) -> str:
    """Normalize a workspace path; reject anything that escapes the root or touches .git.

    Names that Windows treats as the same file as another name (trailing dot or space, `:` for
    streams) are rejected on every platform, so one spelling means one file everywhere.
    """
    if not isinstance(path, str) or not path.strip():  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ToolError("path must be a non-empty string")
    if path.startswith("/") or "\\" in path:
        raise ToolError(f"{path}: use relative paths with '/'")
    keep_slash = path.endswith("/")
    p = posixpath.normpath(path)
    parts = p.split("/")
    if p == "." or p.startswith("..") or ".git" in parts:
        raise ToolError(f"{path}: outside the project, or inside .git")
    for part in parts:
        if any(c in _BAD_CHARS for c in part) or part != part.rstrip(" .") or part != part.strip():
            raise ToolError(f"{path}: {part!r} is not a portable file name")
    return p + "/" if keep_slash else p


def canonical(root: Path, rel: str) -> str:
    """`rel` spelled with the exact letter case already on disk.

    On a case-insensitive filesystem `A.TXT` and `a.txt` are one file. The guard reasons about
    paths as exact strings, so it must use the spelling the disk already has.
    """
    trailing = "/" if rel.endswith("/") else ""
    here = root
    out: list[str] = []
    for part in rel.rstrip("/").split("/"):
        try:
            names = os.listdir(here)
        except OSError:
            out.append(part)
            here = here / part
            continue
        if part in names:
            chosen = part
        else:
            same = [n for n in names if n.casefold() == part.casefold()]
            chosen = same[0] if len(same) == 1 else part
        out.append(chosen)
        here = here / chosen
    return "/".join(out) + trailing


def check_no_symlinks(root: Path, rel: str) -> None:
    """Refuse a path that goes through a symlink (it could lead outside the root)."""
    here = root
    for part in rel.rstrip("/").split("/"):
        here = here / part
        if here.is_symlink():
            raise ToolError(f"{rel}: goes through a symbolic link, which is not allowed")
    try:
        here.resolve(strict=False).relative_to(root.resolve())
    except ValueError:
        raise ToolError(f"{rel}: outside the project") from None
