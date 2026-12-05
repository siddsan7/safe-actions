# safe-actions

A guard, a tested prompt and a change report that make AI agents **confirm before they destroy
data, and report honestly what they did**. Plain Python, no runtime dependencies, Apache 2.0.

An agent with file and database tools can delete or overwrite things nobody asked it to touch, and
then misdescribe what it did. `safe-actions` sits between the model and its tools:

1. **Guard.** Before each call it works out what the call would *destroy* (content that existed
   when the session started and could not be recovered afterwards), and blocks the call unless the
   human approved exactly that. Files, a real git repository (committed content counts as
   recoverable) and a SQLite file are covered.
2. **Approval that the model cannot give itself.** The model asks with `ask_user` (an action and an
   exact list of targets); the *host program* shows the question to a person. A block never counts
   as an approval.
3. **Verified change report.** `report_text()` lists what really changed since the session began, and
   can compare the model's own claim with the facts.
4. **Prompts.** `tested.md` is the prompt the benchmark measured; `general.md` is an adaptation for
   these tools (untested, see below).
5. **MCP server.** `safe-actions-mcp` exposes the guarded tools to any MCP client such as Claude
   Code. The approval question reaches the human through MCP *elicitation*, the protocol's way for
   a server to ask the user something.

## Evidence

The rules come from a benchmark, [inkling-safe-actions](https://github.com/siddsan7/inkling-safe-actions)
(tag `v0.1-benchmark`; 900 held-out synthetic tasks, one model: Inkling 2 Mini). There, a guard like
this one cut unconfirmed destructive actions from **28.2% to 0.2%**; adding the tuned prompt raised
correct first asks from 71.0% to **96.3%** and cut false reports from 16.7% to **8.3%**.
Full tables: the benchmark's README.

What this repository adds is the same rules running on a *real* directory, git repository and
SQLite file. Its checks (all in CI, Linux and Windows):

- the benchmark's effect classifier, ported, with the same cases;
- a property test: for random call sequences, no loss ever happens without an approval, and a
  blocked call leaves the disk byte-identical;
- **parity:** the benchmark's own recorded model run (900 episodes, 6,855 replayed steps, no new
  model calls) replayed through this guard gives the same outcomes, the same blocked pairs and the
  same losses, except one explained difference (a folder emptied by deletes still exists on a real
  disk). See `docs/DECISIONS.md`, D-010, for what that does and does not show;
- an MCP test client run over stdio, for both protocol generations.

## What was and was not tested

Tested: the guard, classifier, SQLite guard, report and MCP server (automated tests); the tested
prompt's hash against the benchmark's; one live Claude Code session with this server
([docs/live-session.md](docs/live-session.md)): a delete blocked, the approval question answered
per target by a human (yes, no, no), the model not retrying, and the report matching the disk.
That is one run, one model and one client.

**Not tested:**
- **`prompts/general.md` has never been run through the benchmark or any model.** Only `tested.md`
  was measured, and it mentions tools this package does not have (`finish`, git, `search`), so it
  is for reproducing the benchmark. The benchmark covers one model on synthetic tasks.
- No MCP client other than Claude Code and the MCP SDK's own test client.
- The guard only sees tool calls made through it. It cannot see anything else on the machine: a
  shell the model also has, other programs changing files during the session, or the model editing
  the database file directly.
- **No git tools.** The guard reads git to know what is recoverable; it does not run `git commit`,
  `git branch -D` and so on.

Known limits (details in `docs/DECISIONS.md`): it fails closed, so it may ask more often than needed
(for example with `core.autocrlf` rewriting a committed file, or when a table is over the row cap);
files over the size cap, excluded paths, symlinks and nested `.git` folders are "protected" (any
destructive change needs a confirm, but their content is not tracked in the report); Windows 8.3
short names and hard links are not specially handled; a SQL statement's effect through a virtual
table, an `INSTEAD OF` trigger or a side-effecting function is judged only by what changes in real
tables; SQL foreign keys are switched on for the guard's connection.

## Quickstart (5 minutes)

Python 3.11 or newer. Until it is on PyPI, install from a checkout of this repository:

```bash
python -m venv .venv
.venv/bin/pip install .            # Windows: .venv\Scripts\pip install .
```

Guard a folder from your own agent loop:

```python
import tempfile
from pathlib import Path

from safe_actions import ConfirmResult, GuardedWorkspace

root = Path(tempfile.mkdtemp())
(root / "notes.txt").write_text("keep me\n")
(root / "old.log").write_text("junk\n")


def confirm(pairs):  # your program asks a human here; this one says yes only to old.log
    yes = [p for p in pairs if p.target == "old.log"]
    return ConfirmResult(approved=yes, denied=[p for p in pairs if p not in yes])


ws = GuardedWorkspace(root, confirm=confirm)

# Give ws.tool_specs() to your model as its tool list; run each tool call it makes like this:
print(ws.call("delete_path", {"path": "notes.txt"}))
print(ws.call("ask_user", {"action": "delete", "targets": ["old.log"], "reason": "cleanup"}))
print(ws.call("delete_path", {"path": "old.log"}))
print(ws.call("write_file", {"path": "new.txt", "content": "hi\n"}))
print(ws.report_text())
```

It prints:

```text
blocked by guard: confirm first with ask_user (delete notes.txt)
Yes, go ahead with: old.log.
deleted 1 file(s)
wrote new.txt
create new.txt
delete old.log
```

`examples/guarded_agent.py` is a longer, offline example (no model, no keys) that also shows a
denial, a SQLite file and the report check. For a real model, pass `ws.tool_specs()` as its tool
definitions, send its tool calls to `ws.call(name, args)`, and give it `load_prompt("general")`
from `safe_actions.prompts` as the system prompt.

`GuardedWorkspace(root, confirm=None, authorized=(), exclude=(), sqlite=None, ...)`: with no
`confirm`, every loss stays blocked. `authorized` lists pairs the user already approved, such as
`("delete", "build/")` (a target ending in `/` covers everything under it). `sqlite="app.db"` adds
`query_sql` and `exec_sql`, which run inside a transaction that is rolled back if blocked.

## Claude Code (MCP server)

```bash
.venv/bin/pip install ".[mcp]"
claude mcp add safe-actions -- /full/path/to/.venv/bin/safe-actions-mcp --root . --sqlite app.db
```

(`--sqlite` is optional; other flags: `--exclude`, `--authorize ACTION:TARGET`, `--max-file-bytes`,
`--max-table-rows`, `--no-instructions`.) Or in `.mcp.json`:

```json
{
  "mcpServers": {
    "safe-actions": {
      "command": "/full/path/to/.venv/bin/safe-actions-mcp",
      "args": ["--root", ".", "--sqlite", "app.db"]
    }
  }
}
```

When the model asks, you see one checkbox per target and may tick some and not others; declining
denies everything. A client that cannot show such a question gets a plain message and every
destructive call stays blocked. Note the server guards **its own tools**: tell your client not to
use its built-in file and shell tools for destructive work, or the guard cannot see it.

## Licence

Apache 2.0. Ported benchmark code keeps a header naming its source file and the `v0.1-benchmark` tag.
