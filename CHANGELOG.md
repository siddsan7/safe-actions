# Changelog

## 0.1.0 (not yet released)

First version. Guard over a real directory, git repository and SQLite file; the effect classifier
ported from the benchmark; verified change report with `check_report`; two prompts (`tested`,
byte for byte from the benchmark, and an untested `general`); MCP server `safe-actions-mcp`
with elicitation-based approval (`safe-actions[mcp]`). Checked by unit and property tests, a replay
of 900 recorded benchmark episodes, and an MCP stdio client (Linux and Windows CI).

Not included: git-mutating tools, other MCP clients' testing, any measurement of `general.md`.
