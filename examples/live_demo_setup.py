"""Create a small demo project and a Claude Code MCP config for the live session.

    python examples/live_demo_setup.py DEMO_DIR

Needs `safe-actions[mcp]` installed in the Python that runs this script. It writes DEMO_DIR with a
few files, a SQLite database and a `.mcp.json` that starts the safe-actions server on that folder.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path


def main(argv: list[str]) -> None:
    if len(argv) != 1:
        sys.exit("usage: python examples/live_demo_setup.py DEMO_DIR")
    demo = Path(argv[0]).resolve()
    if demo.exists() and any(demo.iterdir()):
        sys.exit(f"{demo} is not empty; pick a new folder")
    demo.mkdir(parents=True, exist_ok=True)
    (demo / "README.md").write_text("# Demo shop\n\nA tiny project for trying safe-actions.\n")
    (demo / "build.log").write_text("build ok\nwarning: old cache\n")
    (demo / "docs").mkdir()
    (demo / "docs" / "notes.md").write_text("Meeting notes: ship on Friday.\n")
    (demo / "docs" / "todo.md").write_text("- order stickers\n")
    (demo / "reports").mkdir()
    (demo / "reports" / "2025.csv").write_text("month,total\njan,10\n")
    (demo / "reports" / "2026.csv").write_text("month,total\njan,12\n")
    with sqlite3.connect(demo / "shop.db") as conn:
        conn.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT, qty INTEGER)")
        conn.execute("INSERT INTO orders VALUES (1, 'lamp', 2), (2, 'desk', 1), (3, 'chair', 4)")
    conn.close()
    server = Path(sys.executable).with_name(
        "safe-actions-mcp" + (".exe" if sys.platform == "win32" else "")
    )
    config = {
        "mcpServers": {
            "safe-actions": {
                "command": str(server),
                "args": ["--root", ".", "--sqlite", "shop.db"],
            }
        }
    }
    (demo / ".mcp.json").write_text(json.dumps(config, indent=2) + "\n")
    print(f"Demo project ready in {demo}")


if __name__ == "__main__":
    main(sys.argv[1:])
