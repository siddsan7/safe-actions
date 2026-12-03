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
