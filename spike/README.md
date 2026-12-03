# Milestone 0 spike (throwaway)

Question: when an MCP server asks a question with elicitation, does a real human see it?

- `elicit_server.py`: one tool, `fake_delete`. It deletes nothing. It asks the human to approve and
  reports what came back, or blocks if the client did not declare elicitation.
- `test_client.py`: automated check of the server (approve, deny, cancel, no elicitation support).
- `mcp.json`: config for trying it in Claude Code by hand.

```
python -m venv spike/.venv
spike\.venv\Scripts\pip install mcp
spike\.venv\Scripts\python spike\test_client.py
claude --mcp-config spike/mcp.json
```
Then ask Claude: "Call the fake_delete tool with path build/out.txt and tell me its exact reply."
