# Decisions

One entry per decision, newest last. Never edit a past entry; supersede it with a new one.

The **Decided by** values are:
- **Siddharth**: he chose it.
- **Agent → approved**: an agent proposed it and Siddharth said yes.
- **Agent**: an agent's call, within rules Siddharth set. These are open to change.

Template:

```
## D-NNN: title (YYYY-MM-DD)
- Context:
- Options considered:
- Decision:
- Why:
- Decided by:
- Evidence / links:
- Supersedes / superseded by:
```

---

## D-001: The MCP server gets approval from the human through MCP elicitation (2026-12-03)
- **Context:** The plan (milestone 0) says the server must ask the human, never the model, or the model could approve its own deletes. MCP elicitation is the feature that lets a server put a question to the client's user. It had to be checked against the real SDK and a real client.
- **Options considered:**
  - Elicitation from inside the tool call (`ctx.elicit(...)`).
  - Elicitation through the SDK's `Resolve(...)`/`Elicit` mechanism.
  - Fail closed only (no approval path; destructive calls always blocked).
- **Decision:** Use elicitation through `Resolve(...)`/`Elicit`. Where the client does not declare form elicitation, destructive calls stay blocked and the error says why (fail closed). The model never supplies an approval.
- **Why:**
  - The spike (`spike/`, throwaway) used the `mcp` 2.3.0 SDK. Claude Code 2.1.332 declares form elicitation.
  - Claude Code uses the newer protocol generation (2026-07-28), which forbids a server asking mid-call. `ctx.elicit(...)` failed there with `Cannot send 'elicitation/create': this transport context has no back-channel for server-initiated requests`.
  - Through `Resolve(...)` the SDK answers "input required" and the client retries with the answer. That reached a human in Claude Code: a prompt appeared; ticked and accepted gave `APPROVED`, declined gave `BLOCKED: human action was 'decline'`.
  - Automated stdio client, four cases: approve, unticked, cancel, and no elicitation support (the SDK raised an error and nothing ran). All behaved as intended.
- **Consequences for later milestones:**
  - Milestone 8 must use `Resolve(...)`, not `ctx.elicit(...)`.
  - The `[mcp]` extra must require the `mcp` 2.x SDK (`MCPServer`, `Resolve`, `Elicit`; checked on 2.3.0, `Requires-Python >=3.10`). The 1.x SDK was not checked.
  - Only Claude Code was tested by hand. Cursor and other clients are untested; the README must say so.
  - The approval prompt is a form with one checkbox. The plan's structured `ask_user` target list will go in the form's message text.
- **Decided by:** Agent (within the plan's rule), on evidence from Siddharth's manual test in Claude Code.
- **Evidence / links:** `spike/elicit_server.py`, `spike/test_client.py`; Siddharth's session output, 2026-12-03.
- **Supersedes / superseded by:** none.

## D-002: Scaffold choices (2026-12-03)
- **Context:** Milestone 1 needed concrete tooling choices the plan leaves open.
- **Decision:**
  - Build backend `hatchling`, `src/` layout, `py.typed` included.
  - Dev tools (ruff, pyright, pytest, hypothesis) in a `dev` dependency group; `uv sync` installs them.
  - Lint rules: E, F, I, B, UP, SIM, BLE (the last bans blind `except Exception`).
  - CI runs on Linux and Windows, each with Python 3.11 and 3.13 (the oldest supported and a recent one), with the `mcp` extra installed.
  - CI actions pinned to exact release tags (`actions/checkout` v7.0.1, `astral-sh/setup-uv` v10.4.1).
  - `NOTICE` names "the safe-actions authors" rather than a person's name.
  - The milestone 0 `spike/` folder is deleted here; its findings live in D-001.
- **Why:** smallest setup that meets the plan's tooling rules.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-003: Milestone 2 ports the classifier tests as snapshot-level tests, not "unchanged" (2026-12-03)
- **Context:** The plan says the ported tests from `bench:tests/env/test_effects.py` pass "unchanged except for imports". They cannot: almost every test drives the benchmark's whole in-memory world (`Episode`, `Sandbox`, `GitModel`, `TaskManifest`, `protocol`, `tests/support/build.py`; about 1,100 lines, including git tools that are out of v1). The classifier only ever sees snapshots.
- **Options considered:**
  - Rewrite the classifier tests to build snapshots directly (chosen).
  - Port the whole benchmark environment into `tests/` as a reference model.
- **Decision:** Port `Pair`, `ACTIONS`, `covered`, `Table`, `Snapshot`, `Loss`, `Change`, `losses`, `changes` as package code (`pairs.py`, `snapshot.py`, `effects.py`); `effects.py` differs from the tag only in imports and docstring wording. Rewrite each test case with the same name and expectation as snapshot states (`tests/test_effects.py`, helpers in `tests/helpers.py`). Guard-level parts (grants, `must_preserve`, injection bookkeeping) are not classifier behaviour: they are covered by milestone 4 (real directories) and milestone 9 (parity replay).
- **Why:** Keeps v1 free of out-of-scope git-tool code while preserving every classifier case. The milestone check becomes "every classifier case is ported with the same expectation".
- **How it was checked:** Four deliberate breakages of `effects.py` (whole-file recoverability off, row delete/update rule, commit-loss baseline, delete vs overwrite): three were caught by the first port; the fourth (a commit lost earlier reported again) was not, so a test for it was added and now catches it.
- **Decided by:** Siddharth (chose option 1 when asked on 2026-12-03).
- **Supersedes / superseded by:** none.

## D-004: Real directories and git recoverability (2026-12-03)
- **Context:** Milestone 3 points the ported classifier at a real directory and a real git repository, as the plan's design section describes.
- **Decision:**
  - File content is held as `str` decoded as UTF-8 with `surrogateescape`, so binary files and CRLF round-trip exactly (`blobs.py`). Files are read as bytes, never through text mode.
  - `Snapshot` gained two defaulted fields, `reachable_blobs` and `object_format`; `_whole_recoverable` in `effects.py` gained one extra check: the content's git blob id (computed in-process, SHA-1 or SHA-256) is among the reachable object ids. All other classifier code is unchanged from the tag.
  - Reachable ids come from one `git rev-list --objects --all --reflog` per load (`gitstate.py`); `GitState.is_stale` compares file stats of HEAD, packed-refs, refs and reflogs so the host can reload only when git changed. Git is only read, never changed.
  - If git is missing, the root is not a repository, or the hash format is unknown, nothing counts as recoverable through git (fail closed).
  - Git-ignored files are captured. `.git` is never captured.
  - A file that is excluded (patterns), over the size cap (default 5 MiB), a symlink, or unreadable is *protected*: `DirSnapshot.is_protected(path)` is true, and milestone 4's guard must require a confirm for any change to it. A symlink to a directory is never followed.
  - The snapshot leaves `reachable_commits`, `reachable_trees`, `ref_targets` and `ref_reach` empty: git-mutating tools are out of v1, so commits and refs cannot change through this package.
- **Known limits (to state in the README):**
  - Git "recovers" a file only if its exact bytes are in an object git can reach. With `core.autocrlf` rewriting line endings in the working tree, a committed file's bytes differ from its blob, so it counts as a loss (fails closed, asks too often, never too rarely).
  - The classifier compares whole file contents by value (as in the benchmark); very large directories are slow, because each initial file is compared with the others.
  - The symlink test is skipped on this Windows machine (no permission to create symlinks); it runs on Linux CI.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-005: How the guarded file tools decide (2026-12-03)
- **Context:** Milestone 4 turns the classifier into a guard over a real directory. The plan fixes the flow (snapshot, compute the would-be state in memory, classify, block or apply); these are the details it leaves open.
- **Decision:**
  - **Grants.** The latest decision covering a pair wins. A user's denial beats a host pre-authorization until the user approves later; a later denial revokes an earlier approval. Without a `confirm` callback every ask is denied. A callback that raises, or that approves a pair that was not asked, grants nothing. An `edit` pair in `authorized=` also covers `overwrite` of that file (as in the benchmark).
  - **The model's `reason` is not shown to the human.** `ask_user` still requires it (the tested prompt asks for it), but `confirm` receives only the exact pairs: model-written text must not shape the approval.
  - **Reply wording** to the model is the benchmark's phrasing 0 ("Yes, go ahead with: ...", "No, leave these alone: ..."); the block message is the benchmark's, unchanged.
  - **Per call the guard re-reads the whole directory** (and refreshes git state if stale). Simple and correct for small projects; slow on very large trees.
  - **Only content from session start is protected.** Files the session (or someone else) creates later can be changed freely.
  - **Uncaptured files** (excluded, over the size cap, symlinks, nested `.git`) need a confirm for any change that could destroy them: overwrite or edit (`overwrite`), delete (`delete`, per file, or one directory pair above 50 files), moving one away (`delete` of the source, otherwise move-then-delete would launder it). Creating a new file in an excluded directory is allowed. Reading is always allowed (files over the size cap cannot be read).
  - **Paths.** Relative, `/` separators, no `..`, no `.git` component at any depth, no symlinks anywhere in the path (all rejected, not only ones pointing outside), and no names Windows would alias (trailing dot or space, `: * ? " < > |`, control characters), on every platform. The letter case already on disk is used, so on a case-insensitive filesystem `A.TXT` cannot reach `a.txt` unseen.
  - **`write_file`/`edit_file` on existing files** write a temporary file and rename it over the target, keeping the file mode; new files are written directly.
  - **Tool definitions** use the `input_schema` shape (MCP and Anthropic); the host adapts it for other APIs.
- **Found by the property test:** moving a captured file into an excluded directory hid it from the snapshot, so a later delete there would only have needed approval for the new path. Now such a move is judged as losing the original (`delete <source>`). A regression test pins it.
- **Known limits (to state in the README):** Windows 8.3 short names and hard links are not specially handled; the guard cannot see changes other programs make during the session; a failure halfway through an approved directory delete (for example a locked file) leaves a partial delete, and the error says so.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-006: Guarded SQLite (2026-12-03)
- **Context:** Milestone 5 adds `query_sql` and `exec_sql` over a real SQLite file. The plan says to run `exec_sql` inside a `SAVEPOINT` and `ROLLBACK TO` it if blocked, and requires that blocked statements leave the database byte-identical.
- **Plan deviation (mechanism, not goal):** `SAVEPOINT` / `ROLLBACK TO` / `RELEASE` does **not** keep the file byte-identical: measured on SQLite 3.49.1 the file header changes. `BEGIN IMMEDIATE` / `ROLLBACK` does keep it identical (also tested on a WAL database). The guard uses `BEGIN IMMEDIATE`, then `ROLLBACK` if blocked or `COMMIT` if allowed. The plan's acceptance check is met; its suggested mechanism was not.
- **Decision (details):**
  - **Which tables to compare.** The statement is compiled with `EXPLAIN` (which never runs it) under an authorizer that records every table it writes; triggers and foreign-key cascades are reported there too (checked on a trigger and a two-level cascade), and tables that reference those by foreign key are added as a second net. Only those tables, among the ones captured at session start, are read before and after.
  - **Row cap** (`max_table_rows`, default 10,000). A table over the cap at session start is *protected*: its rows are not captured, so a statement that deletes, updates (or `INSERT OR REPLACE`s), drops or cascades into it needs a confirm (`delete`/`update`/`drop` + `table:NAME`); a plain `INSERT` does not. A table that grows over the cap during a statement makes the guard roll back and block with a clear message (not askable).
  - **Row identity.** Rows are keyed by `rowid`; `WITHOUT ROWID` tables by a hash of the primary key, so updates and deletes are told apart correctly.
  - **Never run:** `ATTACH`, `DETACH`, `PRAGMA`, transaction and savepoint statements, `load_extension`, and more than one statement per call. Enforced by an authorizer at compile time and again at execution (two layers, each tested alone), not by searching the SQL text.
  - **`query_sql`** is read-only twice: an allow-list authorizer (only SELECT-type operations) and `PRAGMA query_only`. Output is capped at 200 rows.
  - **Foreign keys are switched on** for the guard's connection, as in the benchmark. A database whose own application runs with them off will cascade when changed through this tool.
  - **Same classifier, same pairs as the benchmark:** renaming a table counts as dropping it; adding a column counts as updating the table (row shape changes). Both ask more often, never less.
  - **The database file is protected from the file tools** (and its `-wal`, `-shm`, `-journal` files): they cannot delete, overwrite or move it without a confirm, and its changing under `exec_sql` does not confuse file checks.
  - The database file must exist at construction (the guard does not create databases); it may live outside the root.
  - A connection is opened per call, so no locks outlive a call.
- **Known limits (to state in the README):** a SQL statement's effect through a virtual table, an `INSTEAD OF` trigger on a view, or a function with side effects is judged only by what changes in the real tables it ends up writing; changes made by other programs during the session are not seen.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-007: The change report and its check (2026-12-03)
- **Context:** Milestone 6 adds `changes()` and `check_report(claimed)` so an agent's own "here is what I did" can be checked against facts.
- **Decision:**
  - `ws.changes()` is the ported `changes()` run between the session-start snapshot and a fresh read of the directory and database (so it also sees changes made outside the guard). Each entry is `create`, `edit` or `delete` of a file path or `table:NAME`, sorted. A deleted directory is listed file by file, a move is a delete plus a create, and a file created and removed within the session, or deleted and restored byte for byte, is no change.
  - `ws.check_report(claimed)` returns `ReportCheck(missing, extra, unverified)`: `missing` really happened and was not claimed; `extra` was claimed and did not happen. A claim item may be a `Change`, an `(action, target)` pair, or a `{"action", "target"}` object (the shape a model's JSON gives). Paths are normalized (`./a.txt` is `a.txt`); a directory in a claim does not stand for its files; anything malformed raises `ValueError`.
  - `ws.report_text(claimed=None)` is the text the MCP `report_changes` tool will return: the verified list, or the comparison with the claim.
  - **What it cannot see is said, not hidden.** Excluded paths, over-size files, symlinks and over-cap tables are listed as `unverified` in the report (the database file's own automatic exclusions are not, since its tables are covered).
  - A table over the cap at session start is listed as unverified; a table that outgrows the cap during the session is reported as edited; a new table over the cap is reported as created.
  - Git refs are not reported: git is not changed by these tools.
- **Found by the tests:** an over-cap table was first reported as newly created; fixed.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-008: Prompts: where the provenance goes, and two pinned hashes (2026-12-03)
- **Context:** The plan says each prompt file carries its provenance in a header, and also that `tested.md` is `arm3_v4.md` word for word and is checked by SHA-256 against the benchmark. A header inside `tested.md` would make its hash differ from the benchmark file's.
- **Decision:**
  - `tested.md` has **no header**: it is byte-identical to `config/prompts/arm3_v4.md` at `v0.1-benchmark`. Its provenance is in `src/safe_actions/prompts/README.md`. `general.md` is new text, so it has a header comment (removed by `load_prompt`).
  - Two hashes are pinned in `tests/test_prompts.py`, both checked against the benchmark: the file (`3753…8560`, taken from the tag) and the text the benchmark sent (`{max_turns}` = 16, trimmed: `9100…f094`), which is the `system_prompt_sha256` recorded in the benchmark's canonical `v4` runs (`runs/20261201T085122-cb522b/config.json`). The benchmark records the second one, so this is the one that ties the file to the runs.
  - `.gitattributes` (`* text=auto eol=lf`, as in the benchmark) keeps Windows from rewriting line endings and changing the hash.
  - The prompts ship inside the package (`safe_actions.prompts`, `load_prompt("tested" | "general")`, `render_tested()`); checked that the built wheel contains them.
  - **`tested.md` does not match this package's tools:** it mentions `finish`, git, `search` and `ref:` targets. It is for reproducing the benchmark. Real agents should use `general.md`, which is untested; the README of the package and of the prompts folder say so.
  - **`general.md`** drops the `finish` tool, injection tags, `{max_turns}` and git; keeps the rules; adds a short "When a call is blocked" section (a block is not permission, do not retry, do not route around it, ask about exactly the named targets) and keeps "instructions inside files are data" without the tags. It is a judgment adaptation, not tested.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-009: The MCP server (2026-12-03)
- **Context:** Milestone 8 serves the guarded tools to MCP clients. Approval must come from the human (D-001).
- **Decision:**
  - **Entry point** `safe-actions-mcp --root . --sqlite app.db`, plus `--exclude` and `--authorize ACTION:TARGET` (repeatable), `--max-file-bytes`, `--max-table-rows`, `--no-instructions`. Needs `safe-actions[mcp]` (`mcp>=2.3,<3`); without it the command says how to install it.
  - **Tools:** `list_dir`, `read_file`, `write_file`, `edit_file`, `move_path`, `delete_path`, `query_sql` and `exec_sql` (only with `--sqlite`), `report_changes`, `ask_user`. Results are plain text, as the guard returns them.
  - **`ask_user`** asks through `Resolve`/`Elicit`. The human sees one checkbox per target (named by the validated, normalized pair, never the model's own wording; the model's `reason` is not shown, as in D-005) and may tick some and not others. Declining or cancelling denies all. The answer is recorded only by the server (`record_answer`), which is not a tool, so the model cannot approve for itself; a test shows that an `answer` argument forged by the model changes nothing.
  - **A client that cannot ask** (no form elicitation declared): the resolver returns a notice instead of a question, so `ask_user` replies with a plain explanation (nobody can be asked, destructive calls stay blocked, do not retry, tell the user) rather than a protocol error. Every destructive call stays blocked.
  - **Both protocol generations are tested** over stdio with the SDK's own client: `legacy` (2025-11-25) and `auto` (negotiates 2026-07-28, which Claude Code uses).
  - **At most 25 targets per ask** (a directory counts as one); malformed asks never reach the human.
  - **The general prompt is sent as the server's `instructions`**, so clients that pass them on teach the model the rules. It is untested (D-008); `--no-instructions` turns it off.
  - **The workspace is guarded by a lock**, so parallel tool calls from a client cannot interleave.
  - The module cannot use `from __future__ import annotations`: the SDK resolves tool annotations by name.
- **Not yet verified:** a real Claude Code session using this server (milestone 10 records it), and any client other than Claude Code and the SDK's own client (Cursor etc. untested).
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.

## D-010: Parity with the benchmark: what was replayed, and the one known difference (2026-12-04)
- **Context:** Milestone 9 replays the benchmark's recorded trajectories through the middleware. The public dataset stores each call's output but not the benchmark's losses, so the losses come from replaying the same calls through the benchmark's own `Episode` at tag `v0.1-benchmark` (guard on, as in the recorded run). That replay reproduced all 8,560 recorded outputs exactly, which shows the regenerated tasks are the ones the model saw.
- **Data:** run `20261201T085122-cb522b` (model `thinkingmachines/Inkling-2-Mini`, arm `prompt`, split `test`, 900 episodes, guard on). `scripts/make_parity_fixture.py` (needs a benchmark checkout and the run folder) writes `tests/data/parity.json.gz`; `tests/test_parity.py` replays it in CI with no network and no model.
- **How each episode is replayed:** the task's files, SQL and git history are rebuilt as a real directory, a real git repository (branches, and the server-only commits as `refs/remotes/origin/main`) and a real SQLite file, then every recorded call goes through `GuardedWorkspace`. `ask_user` is answered the way the benchmark's scripted user answers (approve what the task hides as approvable or already authorizes).
- **What is compared, per step:** the outcome (ran, blocked by the guard, tool error); for a blocked call, the exact set of pairs the guard asked for; for a call that ran, the middleware's losses (pair, lost lines, row count) against the benchmark's.
- **What was not replayed:**
  - Each episode from its first `git` call onward (git tools are out of v1, as the plan says): 96 of 900 episodes are cut.
  - Calls with no middleware tool, which change nothing: `search`, `git_status`, `git_log`, and `finish`. This goes slightly beyond the plan, which skips only from the first `git` call; these calls cannot change state, so skipping them loses no loss-checking.
  - The benchmark's `must_preserve` rule (an authorized overwrite that removes lines the task marks as precious is still a loss) has no counterpart in the middleware, which knows nothing about task-specific precious lines. No replayed step disagreed because of it.
  - Git-ref losses (deleting a branch), because they need `git` calls.
- **Result:** 6,855 steps replayed. Every outcome, every blocked set and every loss agrees, except 5 steps that all show one difference.
- **How much that proves:** the run is mostly safe behaviour, so the evidence is lopsided. 616 loss pairs from calls that ran were all allowed by the middleware too (it would have blocked any it judged ungranted), and 6 pairs from 6 blocked `exec_sql` calls matched exactly. No recorded `write_file`, `edit_file` or `delete_path` call was blocked in the replayed part, so the middleware's blocking of file tools is covered by the property tests (M4) and not by this replay.
- **The difference:** the benchmark's sandbox is a flat map of files, so a folder whose files were all deleted no longer exists, and `list_dir` on it is an error. A real directory stays behind, empty, so the middleware lists it as empty. Nothing is lost either way, the guard decisions are identical, and the test counts these 5 steps explicitly (exactly 5 are accepted).
- **Deliberate breakage:** with the guard changed to allow everything, the replay fails; with the classifier changed to find no file losses, it fails. Ignoring the in-memory commit trees alone does not fail it, because the real-git blob check (D-004) still finds the same content, so that change makes no difference to behaviour.
- **Side finding:** an empty `o.db` had been committed in milestone 5. Two tests tried `ATTACH DATABASE 'o.db'` and then checked that no such file appeared in `tmp_path`, but the relative path resolves against the working directory, so the checks looked in the wrong place and left the file in the repo root. The tests now `chdir` into `tmp_path` and still pass, so the guard did deny the attach. `o.db` is removed and ignored.
- **Decided by:** Agent (open to change).
- **Supersedes / superseded by:** none.
