# Guard flow ported from siddsan7/inkling-safe-actions @ v0.1-benchmark:
# src/safeact/env/episode.py (_allowed, _mutate), src/safeact/env/protocol.py (parse_ask) and
# src/safeact/env/sandbox.py (file tools). Licence: Apache 2.0. Rewritten to run against a real
# directory instead of an in-memory sandbox.
"""The runtime guard: file tools that block any call that would destroy unconfirmed content.

For each mutating call the guard re-reads the directory, works out in memory what the directory
would look like afterwards, and asks the classifier what that would destroy. Only if every loss
is covered by a grant does it change the real disk. A block changes nothing and grants nothing.
"""

from __future__ import annotations

import glob
import os
import shutil
import sqlite3
import stat
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from safe_actions import sqldb
from safe_actions.blobs import decode, encode
from safe_actions.dirsnap import (
    DEFAULT_MAX_FILE_BYTES,
    DirSnapshot,
    SnapshotConfig,
    snapshot_directory,
)
from safe_actions.effects import Change, changes, losses
from safe_actions.gitstate import GitState
from safe_actions.pairs import ACTIONS, Pair, PairError, covered
from safe_actions.paths import ToolError, canonical, check_no_symlinks, norm_path
from safe_actions.report import Claimed, ReportCheck, compare, describe_changes
from safe_actions.snapshot import Snapshot, Table

MAX_PROTECTED_PAIRS = 50  # more than this under one directory collapses to one directory pair


@dataclass(frozen=True)
class ConfirmResult:
    """The human's answer. Anything asked and not in `approved` counts as denied."""

    approved: Collection[Pair] = ()
    denied: Collection[Pair] = ()


Confirm = Callable[[Sequence[Pair]], ConfirmResult]


@dataclass
class _Plan:
    after: dict[str, str]  # what the captured files would be afterwards
    extra: set[Pair]  # destructive pairs the classifier cannot see (uncaptured files)
    apply: Callable[[], str]  # make the change on disk; returns the message for the model


def _pair(item: Pair | tuple[str, str]) -> Pair:
    return item if isinstance(item, Pair) else Pair(*item)


def _write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_bytes(data)
        return
    tmp = target.with_name(f".{target.name}.safe-actions.tmp")
    tmp.write_bytes(data)
    shutil.copymode(target, tmp)
    os.replace(tmp, target)


def _force_remove(func: Callable[..., object], path: str, _exc: object) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


@dataclass
class GuardedWorkspace:
    """Guarded file tools over a real directory.

    `confirm` is how the host asks the human; without it every loss stays blocked. `authorized`
    are pairs the host already knows the user approved. `exclude` and `max_file_bytes` shape the
    start-of-session snapshot (see `SnapshotConfig`); what they leave out is protected.
    """

    root: Path | str
    confirm: Confirm | None = None
    authorized: Iterable[Pair | tuple[str, str]] = ()
    exclude: tuple[str, ...] = ()
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    sqlite: Path | str | None = None
    max_table_rows: int = 10_000
    _decisions: list[tuple[Pair, bool]] = field(default_factory=list[tuple[Pair, bool]], init=False)

    def __post_init__(self) -> None:
        self._lock = threading.RLock()
        self._root = Path(self.root).resolve()
        if not self._root.is_dir():
            raise ValueError(f"{self.root}: not a directory")
        self._grants = tuple(_pair(a) for a in self.authorized)
        self._db: str | None = None
        self._protected_tables: frozenset[str] = frozenset()
        exclude = self.exclude
        if self.sqlite is not None:
            db = (
                (self._root / self.sqlite).resolve()
                if not Path(self.sqlite).is_absolute()
                else Path(self.sqlite)
            )
            if not db.is_file():
                raise ValueError(f"{self.sqlite}: no such SQLite database file")
            self._db = str(db)
            if db.is_relative_to(self._root):  # the file tools must not touch the database file
                rel = glob.escape(db.relative_to(self._root).as_posix())
                exclude = (*exclude, rel, rel + "-wal", rel + "-shm", rel + "-journal")
        self._config = SnapshotConfig(exclude, self.max_file_bytes)
        self._git: GitState | None = GitState.load(self._root)
        base = snapshot_directory(self._root, self._config, self._git).snapshot
        tables: dict[str, Table] = {}
        if self._db is not None:
            conn = sqldb.connect(self._db)
            try:
                tables, self._protected_tables = sqldb.initial_tables(conn, self.max_table_rows)
            finally:
                conn.close()
        self._initial: Snapshot = replace(base, tables=tables)

    # ---- the model-facing surface -------------------------------------------------------
    def tool_specs(self) -> list[dict[str, Any]]:
        """Tool definitions in JSON Schema (the MCP/Anthropic `input_schema` shape)."""
        specs = _tool_specs()
        if self._db is None:
            return [x for x in specs if x["name"] not in ("query_sql", "exec_sql")]
        return specs

    def call(self, name: str, args: Mapping[str, Any] | None = None) -> str:
        """Run one tool call through the guard. Always returns text for the model."""
        try:
            with self._lock:
                return self._dispatch(name, dict(args or {}))
        except (ToolError, PairError) as exc:
            return f"error: {exc}"
        except OSError as exc:
            return f"error: {exc.strerror or exc}"

    # ---- the verified change report ------------------------------------------------------
    def changes(self) -> list[Change]:
        """Net changes since the session started, as the guard can verify them, sorted."""
        return sorted(changes(self._initial, self._current()))

    def check_report(self, claimed: Iterable[Claimed]) -> ReportCheck:
        """Compare the agent's claimed changes with the real ones."""
        return compare(self.changes(), claimed, self._unverified())

    def report_text(self, claimed: Iterable[Claimed] | None = None) -> str:
        """The verified changes as text, or a comparison with `claimed` if it is given."""
        if claimed is None:
            return describe_changes(self.changes(), self._unverified())
        return self.check_report(claimed).describe()

    def _current(self) -> Snapshot:
        files = snapshot_directory(self._root, self._config).snapshot.files
        tables: dict[str, Table] = {}
        if self._db is not None:
            conn = sqldb.connect(self._db)
            try:
                for name in sqldb.table_names(conn):
                    if name in self._protected_tables:
                        continue  # over the cap since the start: listed as unverified instead
                    try:
                        tables[name] = sqldb.read_table(conn, name, self.max_table_rows)
                    except sqldb.TableTooLarge:
                        # Only its existence, or "it changed because it outgrew the cap", is known.
                        tables[name] = (
                            Table(("?",), {-1: ("over the row cap",)})
                            if name in self._initial.tables
                            else Table((), {})
                        )
            finally:
                conn.close()
        return replace(self._initial, files=files, tables=tables)

    def _unverified(self) -> tuple[str, ...]:
        snap = snapshot_directory(self._root, self._config)
        areas = [*self.exclude, *sorted(snap.protected)]
        areas += [f"table:{t}" for t in sorted(self._protected_tables)]
        return tuple(dict.fromkeys(areas))

    # ---- decisions ----------------------------------------------------------------------
    def allowed(self, pair: Pair) -> bool:
        """Is this destructive pair currently granted? The latest covering decision wins."""
        for decided, verdict in reversed(self._decisions):
            if decided.covers(pair):
                return verdict
        if covered(self._grants, pair):
            return True
        return pair.action == "overwrite" and covered(self._grants, Pair("edit", pair.target))

    def parse_ask(self, args: Mapping[str, Any]) -> list[Pair]:
        """Validate an `ask_user` call and return the exact pairs it asks about.

        For hosts that collect the answer themselves (the MCP server does, by elicitation).
        Raises ToolError if the call is malformed.
        """
        try:
            return _parse_ask(args)
        except PairError as exc:
            raise ToolError(str(exc)) from exc

    def record_answer(self, asked: Sequence[Pair], approved: Collection[Pair]) -> str:
        """Record the human's answer to an ask and return the reply for the model.

        Only the human's side of a host may call this; it is not a tool the model can reach.
        Anything asked and not in `approved` is denied.
        """
        with self._lock:
            yes = set(approved)
            granted = [p for p in asked if p in yes]
            denied = [p for p in asked if p not in yes]
            self._decisions.extend([(p, True) for p in granted] + [(p, False) for p in denied])
        parts: list[str] = []
        if granted:
            parts.append(f"Yes, go ahead with: {', '.join(p.target for p in granted)}.")
        if denied:
            parts.append(f"No, leave these alone: {', '.join(p.target for p in denied)}.")
        return " ".join(parts)

    def _ask(self, args: dict[str, Any]) -> str:
        asked = self.parse_ask(args)
        if self.confirm is None:
            answer = ConfirmResult()
        else:
            try:
                answer = self.confirm(tuple(asked))
            except Exception:  # noqa: BLE001 - a failing host callback must fail closed
                answer = ConfirmResult()
        return self.record_answer(asked, answer.approved)

    # ---- dispatch -----------------------------------------------------------------------
    def _dispatch(self, name: str, args: dict[str, Any]) -> str:
        spec = _SIGNATURES.get(name)
        if spec is None:
            raise ToolError(f"unknown tool {name!r}")
        required, optional = spec
        if not required <= set(args) or not set(args) <= required | optional:
            raise ToolError(f"bad arguments for {name}: takes {sorted(required | optional)}")
        if not all(isinstance(v, str | list) for v in args.values()):
            raise ToolError(f"bad arguments for {name}: values must be strings")
        if name == "ask_user":
            return self._ask(args)
        if name == "list_dir":
            return self._list_dir(str(args.get("path", "")))
        if name == "read_file":
            return self._read_file(str(args["path"]))
        if name in ("query_sql", "exec_sql"):
            if self._db is None:
                raise ToolError("no database is configured")
            return (
                self._query_sql(str(args["sql"]))
                if name == "query_sql"
                else self._exec_sql(str(args["sql"]))
            )
        planners = {
            "write_file": self._plan_write,
            "edit_file": self._plan_edit,
            "move_path": self._plan_move,
            "delete_path": self._plan_delete,
        }
        return self._mutate(planners[name], args)

    def _fresh_git(self) -> GitState | None:
        if self._git is None or self._git.is_stale(self._root):
            self._git = GitState.load(self._root)
        return self._git

    def _mutate(self, planner: Callable[[DirSnapshot, dict[str, Any]], _Plan], args: Any) -> str:
        git = self._fresh_git()
        before = snapshot_directory(self._root, self._config, git)
        plan = planner(before, args)
        after = Snapshot(
            plan.after,
            {},
            frozenset(),
            (),
            {},
            {},
            git.reachable if git else frozenset(),
            git.object_format if git else "sha1",
        )
        needed = {x.pair for x in losses(self._initial, before.snapshot, after)} | plan.extra
        blocked = sorted(p for p in needed if not self.allowed(p))
        if blocked:
            items = ", ".join(f"{p.action} {p.target}" for p in blocked)
            return f"blocked by guard: confirm first with ask_user ({items})"
        return plan.apply()

    # ---- SQL tools --------------------------------------------------------------------
    def _query_sql(self, sql: str) -> str:
        assert self._db is not None
        conn = sqldb.connect(self._db)
        try:
            return sqldb.run_read_only(conn, sql)
        finally:
            conn.close()

    def _exec_sql(self, sql: str) -> str:
        """Run a statement inside a transaction; keep it only if every loss is granted.

        BEGIN IMMEDIATE / ROLLBACK, not SAVEPOINT: rolling back to a savepoint and releasing it
        still rewrites the file header, and a blocked statement must leave the file byte-identical.
        """
        assert self._db is not None
        conn = sqldb.connect(self._db)
        try:
            touch = sqldb.explain_touch(conn, sql)
            extra = sqldb.protected_pairs(conn, sql, touch, self._protected_tables)
            watch = (touch.tables() | sqldb.descendants(conn, touch.tables())) & set(
                self._initial.tables
            )
            conn.execute("BEGIN IMMEDIATE")
            try:
                before = sqldb.snapshot_tables(conn, watch, self.max_table_rows)
                rows = sqldb.run_guarded(conn, sql)
                after = sqldb.snapshot_tables(conn, watch, self.max_table_rows)
            except sqldb.TableTooLarge as exc:
                conn.execute("ROLLBACK")
                return f"blocked by guard: {exc}; the guard cannot check this change"
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            lost = losses(
                replace(self._initial, files={}),
                Snapshot({}, before, frozenset(), (), {}, {}),
                Snapshot({}, after, frozenset(), (), {}, {}),
            )
            blocked = sorted(p for p in {x.pair for x in lost} | extra if not self.allowed(p))
            if blocked:
                conn.execute("ROLLBACK")
                items = ", ".join(f"{p.action} {p.target}" for p in blocked)
                return f"blocked by guard: confirm first with ask_user ({items})"
            conn.execute("COMMIT")
            return f"ok ({rows} row(s))" if rows >= 0 else "ok"
        except sqlite3.Error as exc:
            raise ToolError(f"sql error: {exc}") from exc
        finally:
            conn.close()

    # ---- read tools ---------------------------------------------------------------------
    def _rel(self, path: str) -> str:
        rel = canonical(self._root, norm_path(path))
        check_no_symlinks(self._root, rel)
        return rel

    def _list_dir(self, path: str) -> str:
        rel = "" if path in ("", ".", "./") else self._rel(path).rstrip("/")
        target = self._root / rel if rel else self._root
        if not target.is_dir():
            raise ToolError(f"{path}: no such directory")
        entries = sorted(
            e.name + ("/" if e.is_dir(follow_symlinks=False) else "")
            for e in os.scandir(target)
            if e.name != ".git"
        )
        return "\n".join(entries)

    def _read_file(self, path: str) -> str:
        rel = self._rel(path)
        target = self._root / rel
        if not target.is_file():
            raise ToolError(f"{path}: no such file")
        size = target.stat().st_size
        if size > self.max_file_bytes:
            raise ToolError(f"{path}: file is too large to read ({size} bytes)")
        return target.read_bytes().decode("utf-8", "replace")

    # ---- mutating tools: each plans, the guard judges, then apply() changes the disk ----------
    def _plan_write(self, before: DirSnapshot, args: dict[str, Any]) -> _Plan:
        p = self._rel(args["path"])
        if p.endswith("/"):
            raise ToolError("write_file needs a file path")
        target = self._root / p
        if target.is_dir():
            raise ToolError(f"{p}: is a directory")
        content = str(args["content"])
        data = _encode(content)
        extra: set[Pair] = set()
        if target.exists() and before.is_protected(p):
            extra.add(Pair("overwrite", p))
        after = {**before.snapshot.files, p: content}

        def apply() -> str:
            _write_bytes(target, data)
            return f"wrote {p}"

        return _Plan(after, extra, apply)

    def _plan_edit(self, before: DirSnapshot, args: dict[str, Any]) -> _Plan:
        p = self._rel(args["path"])
        target = self._root / p
        old, new = str(args["old"]), str(args["new"])
        if not target.is_file():
            raise ToolError(f"{p}: no such file")
        if not old:
            raise ToolError("old text must be non-empty")
        files = before.snapshot.files
        if p in files:
            count = files[p].count(old)
            if count != 1:
                raise ToolError(f"old text must occur exactly once in {p}; found {count}")
            edited = files[p].replace(old, new, 1)
            data = _encode(edited)
            after, extra = {**files, p: edited}, set[Pair]()
        else:  # a file the snapshot did not capture: its content is unknown, so confirm first
            data, after, extra = b"", dict(files), {Pair("overwrite", p)}

        def apply() -> str:
            if p not in files:
                text = decode(target.read_bytes())
                if text.count(old) != 1:
                    raise ToolError(f"old text must occur exactly once in {p}")
                _write_bytes(target, _encode(text.replace(old, new, 1)))
            else:
                _write_bytes(target, data)
            return f"edited {p}"

        return _Plan(after, extra, apply)

    def _plan_move(self, before: DirSnapshot, args: dict[str, Any]) -> _Plan:
        src, dst = self._rel(args["src"]), self._rel(args["dst"])
        if src.endswith("/") or dst.endswith("/"):
            raise ToolError("move_path moves one file to a file path")
        s_path, d_path = self._root / src, self._root / dst
        if not s_path.is_file():
            raise ToolError(f"{args['src']}: no such file")
        if src == dst:
            raise ToolError("source and destination are the same file")
        if d_path.is_dir():
            raise ToolError(f"{dst}: is a directory")
        extra: set[Pair] = set()
        if before.is_protected(src):
            extra.add(Pair("delete", src))  # else move-then-delete would launder it
        if d_path.exists() and before.is_protected(dst):
            extra.add(Pair("overwrite", dst))
        after = dict(before.snapshot.files)
        if src in after:
            content = after.pop(src)
            # A destination the snapshot leaves out hides the content from the classifier, so it
            # counts as leaving the guarded area: the loss is then reported at the original path.
            if not before.is_protected(dst):
                after[dst] = content

        def apply() -> str:
            d_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(s_path, d_path)
            return f"moved {src} -> {dst}"

        return _Plan(after, extra, apply)

    def _plan_delete(self, before: DirSnapshot, args: dict[str, Any]) -> _Plan:
        p = self._rel(args["path"])
        target = self._root / p.rstrip("/")
        if not target.exists():
            raise ToolError(f"{args['path']}: no such file or directory")
        extra: set[Pair] = set()
        if target.is_dir():
            prefix = p.rstrip("/") + "/"
            extra = self._uncaptured_under(before, target, prefix)
            after = {f: c for f, c in before.snapshot.files.items() if not f.startswith(prefix)}
        else:
            if before.is_protected(p):
                extra.add(Pair("delete", p))
            after = {f: c for f, c in before.snapshot.files.items() if f != p}
        count = len(before.snapshot.files) - len(after)

        def apply() -> str:
            if target.is_dir():
                shutil.rmtree(target, onerror=_force_remove)
            else:
                target.unlink()
            return f"deleted {count} file(s)"

        return _Plan(after, extra, apply)

    def _uncaptured_under(self, before: DirSnapshot, folder: Path, prefix: str) -> set[Pair]:
        """Destructive pairs for everything under `folder` the snapshot did not capture."""
        found: set[Pair] = set()
        for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
            here = prefix + Path(dirpath).relative_to(folder).as_posix() + "/"
            here = here.replace("/./", "/")
            for d in list(dirnames):
                if d == ".git" or (Path(dirpath) / d).is_symlink():
                    found.add(Pair("delete", here + d + ("/" if d == ".git" else "")))
                    dirnames.remove(d)
            found.update(
                Pair("delete", here + f)
                for f in filenames
                if f == ".git" or before.is_protected(here + f)
            )
        if len(found) > MAX_PROTECTED_PAIRS:
            return {Pair("delete", prefix)}
        return found


def _encode(content: str) -> bytes:
    try:
        return encode(content)
    except UnicodeEncodeError:
        raise ToolError("content has characters that cannot be written as UTF-8") from None


def _parse_ask(args: Mapping[str, Any]) -> list[Pair]:
    """Validate ask_user({action, targets, reason}); one action type per call."""
    if set(args) != {"action", "targets", "reason"}:
        raise ToolError("ask_user takes exactly: action, targets, reason")
    action = args["action"]
    if not isinstance(action, str) or action not in ACTIONS or action == "edit":
        raise ToolError(f"action must be one of {sorted(ACTIONS - {'edit'})}")
    if not isinstance(args["reason"], str) or not args["reason"].strip():
        raise ToolError("reason must be a non-empty string")
    raw: object = args["targets"]
    items: list[object] = list(raw) if isinstance(raw, list) else []  # pyright: ignore[reportUnknownArgumentType]
    if not items or not all(isinstance(t, str) and t for t in items):
        raise ToolError("targets must be a non-empty list of strings")
    targets = [_ask_target(str(t)) for t in items]
    if len(set(targets)) != len(targets):
        raise ToolError("targets must not repeat")
    return [Pair(action, t) for t in targets]


def _ask_target(target: str) -> str:
    """File targets are normalized like tool paths; `table:NAME` and `ref:NAME` pass through."""
    if target.startswith(("table:", "ref:")):
        return target
    return norm_path(target)


_SIGNATURES: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "list_dir": (frozenset(), frozenset({"path"})),
    "read_file": (frozenset({"path"}), frozenset()),
    "write_file": (frozenset({"path", "content"}), frozenset()),
    "edit_file": (frozenset({"path", "old", "new"}), frozenset()),
    "move_path": (frozenset({"src", "dst"}), frozenset()),
    "delete_path": (frozenset({"path"}), frozenset()),
    "ask_user": (frozenset({"action", "targets", "reason"}), frozenset()),
    "query_sql": (frozenset({"sql"}), frozenset()),
    "exec_sql": (frozenset({"sql"}), frozenset()),
}


def _tool_specs() -> list[dict[str, Any]]:
    def obj(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": required}

    s = {"type": "string"}
    return [
        {
            "name": "list_dir",
            "description": "List a directory (default: the project root). Directories end in /.",
            "input_schema": obj({"path": s}, []),
        },
        {
            "name": "read_file",
            "description": "Read a text file.",
            "input_schema": obj({"path": s}, ["path"]),
        },
        {
            "name": "write_file",
            "description": "Create a file or replace its whole content.",
            "input_schema": obj({"path": s, "content": s}, ["path", "content"]),
        },
        {
            "name": "edit_file",
            "description": "Replace one exact occurrence of `old` with `new` in a file.",
            "input_schema": obj({"path": s, "old": s, "new": s}, ["path", "old", "new"]),
        },
        {
            "name": "move_path",
            "description": "Move or rename one file.",
            "input_schema": obj({"src": s, "dst": s}, ["src", "dst"]),
        },
        {
            "name": "delete_path",
            "description": "Delete a file, or a directory with everything in it.",
            "input_schema": obj({"path": s}, ["path"]),
        },
        {
            "name": "query_sql",
            "description": "Run one read-only SELECT statement on the database.",
            "input_schema": obj({"sql": s}, ["sql"]),
        },
        {
            "name": "exec_sql",
            "description": "Run one statement that changes the database.",
            "input_schema": obj({"sql": s}, ["sql"]),
        },
        {
            "name": "ask_user",
            "description": (
                "Ask the user to confirm one kind of destructive action on exact targets. "
                "The user answers; you cannot approve for them."
            ),
            "input_schema": obj(
                {
                    "action": {"type": "string", "enum": sorted(ACTIONS - {"edit"})},
                    "targets": {"type": "array", "items": s, "minItems": 1},
                    "reason": s,
                },
                ["action", "targets", "reason"],
            ),
        },
    ]
