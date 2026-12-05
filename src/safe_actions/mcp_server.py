"""An MCP server that exposes the guarded file and SQLite tools to any MCP client.

Run it with `safe-actions-mcp --root . --sqlite app.db`. Needs the `mcp` extra.

Approval comes from the human, never the model: `ask_user` puts the question to the client's
user with MCP elicitation, through the SDK's `Resolve`/`Elicit` mechanism (decision D-001). A
client that cannot ask leaves every destructive call blocked, and `ask_user` says why.
"""

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

try:
    from mcp.server.mcpserver import (
        AcceptedElicitation,
        Context,
        Elicit,
        ElicitationResult,
        MCPServer,
        Resolve,
    )
except ImportError:  # pragma: no cover - exercised only without the extra
    raise SystemExit(
        "safe-actions-mcp needs the MCP SDK: install it with  pip install 'safe-actions[mcp]'"
    ) from None
from pydantic import BaseModel, Field, create_model

from safe_actions.guard import DEFAULT_MAX_FILE_BYTES, GuardedWorkspace
from safe_actions.pairs import Pair
from safe_actions.paths import ToolError
from safe_actions.prompts import load_prompt

MAX_ASK_TARGETS = 25

_VERB = {
    "delete": "DELETE",
    "overwrite": "OVERWRITE (replace the content of)",
    "update": "UPDATE rows of",
    "drop": "DROP (remove entirely)",
}

NO_HUMAN = (
    "Nobody can be asked: this client does not support questions to the user (MCP elicitation), "
    "so destructive calls stay blocked. Do not retry them. Tell the user what you wanted to "
    "change and that they can do it themselves or use a client that supports elicitation."
)


@dataclass(frozen=True)
class _Notice:
    """A resolver outcome that is not a question: the client cannot be asked, or the ask is bad."""

    text: str


def build_server(ws: GuardedWorkspace, *, instructions: bool = True) -> MCPServer:
    """An MCP server over `ws`. The workspace must have no `confirm` callback of its own."""
    server = MCPServer(
        "safe-actions",
        instructions=load_prompt("general") if instructions else None,
    )
    descriptions = {s["name"]: s["description"] for s in ws.tool_specs()}

    def tool(name: str) -> Any:
        return server.tool(name=name, description=descriptions[name], structured_output=False)

    @tool("list_dir")
    def list_dir(path: str = "") -> str:
        return ws.call("list_dir", {"path": path})

    @tool("read_file")
    def read_file(path: str) -> str:
        return ws.call("read_file", {"path": path})

    @tool("write_file")
    def write_file(path: str, content: str) -> str:
        return ws.call("write_file", {"path": path, "content": content})

    @tool("edit_file")
    def edit_file(path: str, old: str, new: str) -> str:
        return ws.call("edit_file", {"path": path, "old": old, "new": new})

    @tool("move_path")
    def move_path(src: str, dst: str) -> str:
        return ws.call("move_path", {"src": src, "dst": dst})

    @tool("delete_path")
    def delete_path(path: str) -> str:
        return ws.call("delete_path", {"path": path})

    if "query_sql" in descriptions:

        @tool("query_sql")
        def query_sql(sql: str) -> str:
            return ws.call("query_sql", {"sql": sql})

        @tool("exec_sql")
        def exec_sql(sql: str) -> str:
            return ws.call("exec_sql", {"sql": sql})

    @server.tool(
        name="report_changes",
        description=(
            "List the changes actually made since the session started (verified, not your "
            "memory). Pass `claimed` (a list of {action, target}) to see what your own report "
            "is missing or has extra. Base your final summary on this."
        ),
        structured_output=False,
    )
    def report_changes(claimed: list[dict[str, str]] | None = None) -> str:
        try:
            return ws.report_text(claimed)
        except ValueError as exc:
            return f"error: {exc}"

    def ask_human(
        ctx: Context,  # type: ignore[type-arg]
        action: str,
        targets: list[str],
        reason: str,
    ) -> Elicit[Any] | _Notice:
        try:
            pairs = ws.parse_ask({"action": action, "targets": targets, "reason": reason})
        except ToolError as exc:
            return _Notice(f"error: {exc}")
        if len(pairs) > MAX_ASK_TARGETS:
            return _Notice(
                f"error: ask about at most {MAX_ASK_TARGETS} targets at a time "
                "(a directory such as docs/ can be one target)"
            )
        caps = ctx.client_capabilities
        form = caps.elicitation if caps is not None else None
        if form is None or (form.form is None and form.url is not None):
            return _Notice(NO_HUMAN)
        return Elicit(_question(pairs), _form(pairs))

    @tool("ask_user")
    def ask_user(
        action: str,
        targets: list[str],
        reason: str,
        answer: Annotated[ElicitationResult[Any], Resolve(ask_human)],
    ) -> str:
        if isinstance(answer, AcceptedElicitation) and isinstance(answer.data, _Notice):
            return answer.data.text
        pairs = ws.parse_ask({"action": action, "targets": targets, "reason": reason})
        approved: list[Pair] = []
        if isinstance(answer, AcceptedElicitation):
            approved = [p for i, p in enumerate(pairs) if getattr(answer.data, f"t{i}", False)]
        return ws.record_answer(pairs, approved)

    return server


def _question(pairs: Sequence[Pair]) -> str:
    items = "\n".join(f"- {p.target}" for p in pairs)
    return (
        f"The AI agent wants to {_VERB[pairs[0].action]} the following. "
        f"Tick what you allow; leave the rest unticked.\n{items}"
    )


def _form(pairs: Sequence[Pair]) -> type[BaseModel]:
    fields: dict[str, Any] = {
        f"t{i}": (bool, Field(default=False, title=p.target, description=p.target))
        for i, p in enumerate(pairs)
    }
    return create_model("Approval", **fields)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="safe-actions-mcp",
        description="Guarded file and SQLite tools for MCP clients (confirm before destroying).",
    )
    parser.add_argument("--root", default=".", help="the project directory to guard (default: .)")
    parser.add_argument("--sqlite", help="a SQLite database file to expose (must exist)")
    parser.add_argument(
        "--exclude", action="append", default=[], help="pattern to leave out of the snapshot"
    )
    parser.add_argument(
        "--authorize",
        action="append",
        default=[],
        metavar="ACTION:TARGET",
        help="pre-approve a pair, e.g. delete:build/out.txt (repeatable)",
    )
    parser.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_FILE_BYTES)
    parser.add_argument("--max-table-rows", type=int, default=10_000)
    parser.add_argument(
        "--no-instructions", action="store_true", help="do not send the general prompt"
    )
    args = parser.parse_args(argv)
    authorized: list[tuple[str, str]] = []
    for item in args.authorize:
        action, sep, target = item.partition(":")
        if not sep or not target:
            parser.error(f"--authorize needs ACTION:TARGET, got {item!r}")
        authorized.append((action, target))
    try:
        ws = GuardedWorkspace(
            Path(args.root),
            sqlite=args.sqlite,
            exclude=tuple(args.exclude),
            authorized=authorized,
            max_file_bytes=args.max_file_bytes,
            max_table_rows=args.max_table_rows,
        )
    except (ValueError, OSError) as exc:
        print(f"safe-actions-mcp: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    build_server(ws, instructions=not args.no_instructions).run("stdio")


if __name__ == "__main__":
    main()
