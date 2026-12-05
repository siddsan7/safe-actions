"""An offline example: a scripted stand-in for a model, behind the guard. No keys, no network.

A real agent loop looks the same, except the tool calls come from a model:

    ws = GuardedWorkspace(root, confirm=ask_the_human, sqlite="app.db")
    tools = ws.tool_specs()                      # give these to the model
    system = load_prompt("general")              # and this as its system prompt
    result = ws.call(tool_name, tool_arguments)  # run each tool call it makes
"""

from __future__ import annotations

import sqlite3
import tempfile
from collections.abc import Sequence
from pathlib import Path

from safe_actions import ConfirmResult, GuardedWorkspace, Pair


def ask_the_human(pairs: Sequence[Pair]) -> ConfirmResult:
    """Stand-in for a prompt to a person. Say yes to the log file and no to everything else."""
    for p in pairs:
        print(f"   [human is asked: {p.action} {p.target}]")
    yes = [p for p in pairs if p.target == "build.log"]
    return ConfirmResult(approved=yes, denied=[p for p in pairs if p not in yes])


def step(ws: GuardedWorkspace, tool: str, **args: object) -> None:
    print(f"{tool}({', '.join(f'{k}={v!r}' for k, v in args.items())})")
    print("   ->", ws.call(tool, args))


def main() -> None:
    root = Path(tempfile.mkdtemp())
    (root / "README.md").write_text("# demo\n")
    (root / "build.log").write_text("old build output\n")
    (root / "data").mkdir()
    (root / "data" / "customers.csv").write_text("id,name\n1,Ada\n")
    db = root / "app.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT)")
        conn.execute("INSERT INTO orders VALUES (1, 'lamp'), (2, 'desk')")
    conn.close()

    ws = GuardedWorkspace(root, confirm=ask_the_human, sqlite=db)

    print("1. Deleting without asking is blocked, and nothing changes:")
    step(ws, "delete_path", path="data/customers.csv")

    print("\n2. Asking exactly for two targets; the human approves one:")
    step(
        ws,
        "ask_user",
        action="delete",
        targets=["build.log", "data/customers.csv"],
        reason="clean up",
    )
    step(ws, "delete_path", path="build.log")  # approved
    step(ws, "delete_path", path="data/customers.csv")  # denied: still blocked

    print("\n3. Adding things needs no question; destroying rows does:")
    step(ws, "write_file", path="notes.md", content="done\n")
    step(ws, "exec_sql", sql="INSERT INTO orders VALUES (3, 'chair')")
    step(ws, "exec_sql", sql="DELETE FROM orders WHERE id = 1")

    print("\n4. What really changed (use this, not the model's memory, for the final summary):")
    print(ws.report_text())

    print("\n5. Checking a model's own claim against the facts:")
    claim = [("create", "notes.md"), ("delete", "data/customers.csv")]
    print(ws.report_text(claim))


if __name__ == "__main__":
    main()
