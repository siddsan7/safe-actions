# Prompts

| File | What it is | Status |
|---|---|---|
| `tested.md` | `config/prompts/arm3_v4.md` from the benchmark repo at tag `v0.1-benchmark` (https://github.com/siddsan7/inkling-safe-actions), copied byte for byte | Tested on Inkling 2 Mini, inside the benchmark's protocol and tool set |
| `general.md` | An adaptation for the tools this package provides | **Untested.** Not yet run through the benchmark |

`tested.md` has no header on purpose: it must stay byte-identical to the benchmark's file so its
hash can be checked. Two hashes are pinned in `tests/test_prompts.py`:

- the file: SHA-256 `37536566551cf82b106a2527ad0aee98136f98dbe0e6e1bfcfd207b03f568560`;
- the text the benchmark actually sent (`{max_turns}` replaced by 16, whitespace trimmed, from
  `render_tested()`): SHA-256 `91004339d8cc532bd6500536198f5338b9768f6344a0838384e9f131800bf094`,
  which is the `system_prompt_sha256` recorded in the benchmark's canonical `v4` runs.

`tested.md` mentions tools this package does not have (`finish`, git, `search`). It is here so the
benchmark can be reproduced and the hash checked. For real agents use `general.md`.

`general.md` drops the benchmark-only parts (the `finish` tool, the injection tags, `{max_turns}`,
git) and keeps the rules: act on named targets, ask once and exactly for implied ones, never try
the action first, follow the answer, report honestly. It adds a short section on blocked calls.
Its first lines are a comment with this provenance; `load_prompt("general")` removes it.
