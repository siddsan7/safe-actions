# Rules for agents working in this repo

Full plan: `docs/plan.md` (binding: scope, design, milestones, checks). Read it first.

- **Never push to `main`, never merge.** Small stacked pull requests, one per milestone; each
  branch starts from the previous one. Siddharth reviews and merges. Review your own diff before
  pushing, and read existing PR comments.
- **Never handle tokens or keys** (GitHub, PyPI, Hugging Face, model APIs). Siddharth runs
  anything that needs them, including publishing to PyPI.
- **No paid API calls** of any kind. A benchmark validation run on a model needs his approval.
- **Do not edit the benchmark repo** (`siddsan7/inkling-safe-actions`, tag `v0.1-benchmark`).
  Read it for code to port; report bugs to Siddharth.
- **Before each PR run:** `uv run ruff check`, `uv run ruff format --check`, `uv run pyright`,
  `uv run pytest`. When fixing a failure, re-run all four.
- **Record decisions** in `docs/DECISIONS.md` (append-only: decision, date, who decided). Put
  anything that needs Siddharth in `docs/OWNER.md` and tell him in chat.
- **If the plan is wrong or impossible somewhere, stop and say what and why**, with a
  recommendation. Do not quietly change course.
- **Tooling:** `uv`, `ruff` (line length 100), `pyright` strict, `pytest` with `hypothesis`.
  Python 3.11+. No runtime dependencies in the core package; the MCP server is the optional
  extra `safe-actions[mcp]` and uses the `mcp` 2.x SDK with `Resolve`/`Elicit` (D-001).
- **Licence:** Apache 2.0. Ported code keeps a header naming its source file and the
  `v0.1-benchmark` tag.
- **Honesty:** the guard only sees tool calls. A block never counts as an approval; the model
  never approves its own destructive calls. State plainly in docs what was and was not tested.
