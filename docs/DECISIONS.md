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
