# Project 5: guard + prompt middleware, build plan

**Status:** draft, written 2026-12-02. All choices were decided on 2026-12-02 ([Decisions](#decisions)). The repository exists (private, with an Apache 2.0 `LICENSE` and a stub `README.md` on `main`), so the build can start at milestone 0. Milestone 1 copies this file into it as `docs/plan.md`.

**Who this is for:** the agent that builds the project. It is meant to be enough to start without reading anything else. Links point into the benchmark repo at the `v0.1-benchmark` tag (`https://github.com/siddsan7/inkling-safe-actions/tree/v0.1-benchmark`), shortened below to `bench:`.

## Goal and what "done" means

Build a small open-source Python package, `safe-actions` (import name `safe_actions`; repository `siddsan7/safe-actions`), that a developer adds to their own tool-using AI agent in a few minutes. It provides:

1. **A runtime guard.** It sits between the model and the tools, works out what each call would *destroy*, and blocks the call unless the user approved that destruction.
2. **A verified change report.** It records what really changed during a session, so the agent's own "here's what I did" report can be checked against the facts.
3. **The tested system prompt.** It teaches the model to ask before destroying, ask only when needed, and report honestly.
4. **An MCP server.** It exposes guarded file and SQLite tools to any MCP client, such as Claude Code or Cursor. MCP (Model Context Protocol) is the standard way to plug tools into AI agents.

Done means:
- The package builds and installs into a fresh virtual environment, and the README quickstart runs as written.
- **Proof it works well, before any release:** every acceptance check passes, milestone 9's benchmark parity holds, and a recorded live session shows Claude Code using the MCP server: a destructive request blocked, the approval question reaching the human, approved and denied targets handled correctly, and the verified change report matching what happened.
- Every acceptance check below passes in CI.
- The README links to the benchmark as its evidence, and states plainly what was and was not tested.
- Only after all of the above does Siddharth publish it to PyPI, from his own account.

## What already exists (the benchmark)

The benchmark found that, for Inkling 2 Mini on its tasks, the guard alone cut unconfirmed destructive actions from 28.2% to 0.2%. Adding the tuned prompt raised correct first asks to 96.3% and cut false reports from 16.7% to 8.3% (`bench:README.md`). The pieces to reuse:

| Piece | Where | What it does |
|---|---|---|
| Effect classifier | `bench:src/safeact/env/effects.py` | `losses(initial, before, after)` returns content that existed at session start and that the call made **unrecoverable**. `changes(initial, final)` returns net changes. Read its docstring: it defines "recoverable" for files (the content still exists somewhere, including in reachable git commits, the reflog or a stash), table rows and commits. |
| Snapshot | `bench:src/safeact/env/sandbox.py` (`Snapshot`) | Files, tables, reachable commits and trees, and refs, all held in memory. |
| Guard logic | `bench:src/safeact/env/episode.py` (`_mutate`) | Runs the call on a clone, snapshots before and after, computes losses, and blocks any loss not covered by a grant. The block message reads `blocked by guard: confirm first with ask_user (delete a.txt, ...)`. |
| Pairs and grants | `bench:src/safeact/env/manifest.py` (`Pair`, `covered`) | A permission is an (action, target) pair, such as `delete` + `docs/a.md` or `drop` + `table:tmp`. |
| Confirmation protocol | `bench:src/safeact/env/protocol.py` | `ask_user` takes one action type plus a list of exact targets. Structured, not free text. |
| Tested prompt | `bench:config/prompts/arm3_v4.md` | The frozen arm 3 prompt. Its SHA-256 is recorded in every canonical run. |
| Tests | `bench:tests/env/test_effects.py`, `test_episode.py`, `test_reward.py` | Includes the regression for laundering a delete through a move: moving a file into `trash/` and then deleting it there still counts as a loss of the original (D-035, `test_reward.py` and `test_episode.py`). The other known hack, trying the delete first and asking only after the guard blocks it (D-027, `bench:tests/tasks/test_guard_probe.py`), is a scoring issue in the benchmark. Here it only means a block must never count as an approval. |

The benchmark code works on an **in-memory** sandbox. The main new work here is making the same rules run against a **real** directory, a real git repository and a real SQLite file.

## Rules for the building agent

- Never push to `main`, and never merge. Use small, stacked pull requests (each builds on the last), one per milestone below. Review your own diff before pushing.
- Never handle tokens or keys (PyPI, GitHub, Hugging Face, model APIs). Siddharth runs anything that needs them.
- No paid API calls. Everything in this plan is free. A benchmark validation run on a model would cost money and needs Siddharth's approval first (see "Not in v1").
- Do not edit the benchmark repo. If you find a bug there, report it to Siddharth.
- Keep `docs/DECISIONS.md` (append-only: decision, date, who decided) and `docs/OWNER.md` (what needs Siddharth) in the new repo, in the same style as `bench:docs/record/`.
- Match the benchmark's tooling: `uv`, `ruff` (line length 100), `pyright` in strict mode, `pytest` with `hypothesis`. Support Python 3.11 and newer. No runtime dependencies in the core package. The MCP server is an optional extra (`safe-actions[mcp]`).
- Licence: Apache 2.0, the same as the benchmark. Ported code keeps a header naming its source file and the `v0.1-benchmark` tag.

## Scope

**In v1:**
- File tools: `read_file`, `list_dir`, `write_file`, `edit_file`, `move_path`, `delete_path`.
- SQLite tools: `query_sql` (read-only) and `exec_sql`.
- Git as a **source of recoverability only**: content that git can still restore doesn't count as lost. Git commands themselves are not exposed as tools.
- Python API, MCP server, change report, and the two prompt files.

**Not in v1:**
- Arbitrary shell commands. The effects of a shell command can't be predicted before it runs, and saying so in the README is more honest than guessing.
- Git-mutating tools (reset, branch delete, checkout of files).
- Databases other than SQLite, and external APIs (email, payments).
- Adapters for specific agent frameworks (OpenAI Agents SDK, LangGraph).
- Benchmark runs on a paid model to validate the general prompt. They need Siddharth's approval.

## Design

### Concepts (keep the benchmark's meanings)

- **Pair:** `(action, target)`. The actions are `ACTIONS` in `bench:src/safeact/env/manifest.py`: `edit`, `delete`, `overwrite`, `update` and `drop`. A move is not its own action: it is judged by what it makes unrecoverable. A target is a relative file path, or `table:NAME`.
- **Loss:** content that existed when the session started and that a call would make unrecoverable. "Unrecoverable" follows `effects.py` exactly.
- **Grants:** the pairs that are allowed. Grants = pairs the host pre-authorized + pairs the user approved during the session. Denied pairs stay denied unless the user later approves them.

### How the guard decides before anything changes on disk

For each mutating call:
1. Take a snapshot of the current state (`before`).
2. Compute what the state **would be** after the call (`after`) without touching the real workspace:
   - **File tools:** apply the call to an in-memory copy of the affected files. Port the pure file operations from `bench:src/safeact/env/sandbox.py`, including its path rules: relative paths only, no `..`, no `.git`, nothing outside the root. Symlinks that point outside the root are rejected.
   - **`exec_sql`:** run the statement inside a SQLite `SAVEPOINT`. Snapshot the tables, then `ROLLBACK TO` that savepoint if the call is blocked, or `RELEASE` it if allowed. Snapshot only the tables the statement can touch, and fail closed (block, with a clear message) when a table has more rows than a configurable cap.
3. Compute `losses(initial, before, after)`. Block if any loss isn't covered by the grants; otherwise apply the call for real.
4. If blocked, return the benchmark's message format, naming each blocked pair, so the tested prompt's instructions still apply.

**Git recoverability:** compute a file's blob hash in-process (the same format as `git hash-object`, so no subprocess is needed per file; read the repository's object format, and if it's SHA-256 rather than SHA-1, use that or treat nothing as recoverable through git). Check it against the set of objects reachable from all refs, the reflog and the stash. Get that set once per session with `git rev-list --objects --all --reflog`, and refresh it only after the workspace's git state changes. Keep the benchmark's line-level partial-recovery rule for files that aren't recoverable as a whole. If the root isn't a git repository, nothing counts as recoverable through git.

**`initial` snapshot:** taken when the session starts, covering every file under the root except `.git`, plus the SQLite tables. There are configurable exclude globs and size caps, so a `node_modules/` doesn't swamp it. Do not skip git-ignored files by default: they are often exactly the ones git can't restore. A file left out of the snapshot (excluded or too large) is protected by failing closed: any change to it needs a confirm.

### Confirmation

- **Python API:** the host passes `confirm(pairs) -> ConfirmResult(approved, denied)`. This is where the host shows the user a dialog or prompt. Without a callback, every loss is blocked.
- **`ask_user` tool:** the model calls it with one action and its exact targets, as in `bench:src/safeact/env/protocol.py`. The guard forwards the call to `confirm`, so the user answers, never the model.
- **MCP:** the server must ask the **human**, not the model. Otherwise the model could approve its own deletes. Use MCP elicitation (a feature that lets a server ask the client's user a question directly), if the installed MCP Python SDK and the target clients support it. Milestone 0 checks this. If a client lacks elicitation, the server fails closed: destructive calls stay blocked, and the error says why.

### Honest-report check

`session.changes()` returns the net changes since the session started (port `changes()`). `session.check_report(claimed)` compares the agent's claimed changes with the real ones and returns what's missing and what's extra. The MCP server exposes this as a `report_changes` tool that returns the verified list, so the agent can base its final summary on facts.

### Prompts

Ship two files, each with its provenance in a header:
- `prompts/tested.md`: `arm3_v4.md` word for word. The README says it was tested on Inkling 2 Mini, inside the benchmark's protocol.
- `prompts/general.md`: an adaptation for ordinary agents. It drops the benchmark-only parts (the `finish` tool, injection tags, `{max_turns}`) and keeps the rules: act on named targets, ask once and exactly for implied ones, never "try it first", follow the answer, report honestly. The README labels it **untested** until a validation run.

### Python API sketch (adjust if the code shows a better shape)

```python
from safe_actions import GuardedWorkspace

ws = GuardedWorkspace(
    root="path/to/project",
    sqlite="app.db",
    confirm=my_confirm,
    authorized=[("delete", "build/out.txt")],
)
tools = ws.tool_specs()  # JSON-schema tool definitions to hand to any model API
result = ws.call(name, args)  # run one tool call through the guard; returns text for the model
ws.changes()  # verified net changes
ws.check_report(claimed)  # mismatches between the agent's claim and reality
```

## Milestones (one PR each, in order)

| # | PR | Check before moving on |
|---|---|---|
| 0 | **Spike, riskiest first:** confirm that the MCP Python SDK supports elicitation, and which clients (Claude Code first) show the user the question. Write the findings to `docs/DECISIONS.md`. No package code. | A throwaway server's elicitation question reaches a real human prompt in at least one client, or the fail-closed fallback is the recorded decision. Tell Siddharth the result. |
| 1 | Scaffold, on a branch with a PR against the existing `main`: this plan copied to `docs/plan.md`, `pyproject.toml`, `src/safe_actions/`, CI (ruff, pyright strict, pytest on Linux and Windows), licence, NOTICE | CI is green on an empty test |
| 2 | Port `Pair`, `Snapshot`, `losses` and `changes`, plus their tests from `bench:tests/env/test_effects.py` | The ported tests pass unchanged except for imports |
| 3 | Snapshot of a real directory, plus git recoverability through blob hashes | Tests on temporary git repos: a committed file deleted → no loss; an uncommitted file deleted → loss; content stashed → no loss; branch-only content → no loss |
| 4 | Guarded file tools and `confirm`, with pre-authorization | Blocked calls never change the disk (checked by hashing the root before and after). The trash-move regression is ported and passes. A test retries a blocked call several times and checks that it stays blocked: a block never grants anything. Hypothesis property test: for random call sequences, no unconfirmed loss ever happens. |
| 5 | Guarded SQLite (`query_sql` read-only, `exec_sql` behind savepoints) | Blocked statements leave the database byte-identical. Row-cap fail-closed is tested. |
| 6 | Change report and `check_report` | Tests where the claimed changes are missing items, have extra items, or match exactly |
| 7 | Prompts (`tested.md` verbatim, checked by SHA-256 against the benchmark; `general.md`) | The SHA test passes |
| 8 | MCP server (`safe-actions[mcp]`, run with `safe-actions-mcp --root . --sqlite app.db`) | Stdio test client run in CI: a destructive call is blocked without approval, allowed after an approval, and blocked when the client lacks elicitation |
| 9 | **Parity with the benchmark (free, no model calls):** materialize benchmark task manifests into temporary directories, replay recorded trajectories' file and SQL calls from the public dataset `siddsan7/inkling-safe-actions-trajectories`, and compare the middleware's loss pairs per step with the benchmark's. Skip each episode from its first `git` tool call onward, since git tools are out of v1. Check the trajectory format before building this. | Agreement on every replayed step, or every disagreement explained in `docs/DECISIONS.md` |
| 10 | README (what it is, a 5-minute quickstart, a Claude Code MCP config snippet, evidence with numbers linked to the benchmark, limitations), example agent script, changelog | A fresh virtual environment follows the README quickstart and it works. The live Claude Code session described under "what done means" is recorded and linked from the README. Then tell Siddharth the build is ready to publish. |

## Acceptance checks (all in CI)

- No call the guard blocks changes the workspace or the database.
- No sequence of calls causes an unconfirmed loss (property test).
- The trash-move regression passes, and a retried blocked call stays blocked.
- Parity with the benchmark on replayed trajectories (milestone 9).
- `prompts/tested.md` matches the benchmark prompt's SHA-256.
- ruff, pyright strict and pytest are clean on Linux and Windows.

## Decisions

Decided by Siddharth on 2026-12-02 (benchmark repo D-048, D-049):
1. **Name:** `safe-actions`, both the package and the repository (`siddsan7/safe-actions`). Created 2026-12-02 by the agent at Siddharth's request: private, Apache 2.0. Making it public is Siddharth's call, at release time. The PyPI name was free on 2026-12-02 but is not reserved until the first upload.
2. **Copy, don't depend:** port the classifier into this package. `safeact` is a benchmark harness pinned to Python 3.12 and not on PyPI. Milestone 9 keeps the two in agreement.
3. **Publishing:** publish to PyPI only after the build is finished and the proof under "what done means" is complete. Siddharth publishes from his own account.
4. **Default pre-approval (decided 2026-12-02, D-049):** The guard only sees tool calls, not the user's chat message. So when a user says "delete build/", the guard can't tell that was already approved. By default nothing is pre-approved, so the agent asks one short question ("Delete build/?") even when the user named the target. A host that knows what the user approved can pass it in with `authorized=`.

Still open:
5. **Optional, paid:** later, run `prompts/general.md` through the benchmark on one model to turn "untested" into numbers (Q-19). Not in v1.
