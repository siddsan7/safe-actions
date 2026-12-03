"""Throwaway milestone-0 spike: does an MCP elicitation question reach a human?

Not package code. Run by a client over stdio. One tool, `fake_delete`, deletes nothing: it
asks the human to approve and reports exactly what the client answered.

Uses the SDK's Resolve/Elicit mechanism, which works on both protocol generations: the newer
one (2026-07-28) forbids a server asking mid-call, so the SDK returns "input required" and the
client retries with the answer.
"""

from typing import Annotated

from mcp.server.mcpserver import (
    AcceptedElicitation,
    Elicit,
    ElicitationResult,
    MCPServer,
    Resolve,
)
from pydantic import BaseModel, Field

mcp = MCPServer("safe-actions-spike")


class Approval(BaseModel):
    approve: bool = Field(description="Tick to allow the deletion")


def ask_human(path: str) -> Elicit[Approval]:
    return Elicit(f"Allow deleting {path}?", Approval)


@mcp.tool()
async def fake_delete(
    path: str, answer: Annotated[ElicitationResult[Approval], Resolve(ask_human)]
) -> str:
    """Pretend to delete `path` after asking the human. Deletes nothing."""
    if isinstance(answer, AcceptedElicitation) and answer.data.approve:
        return f"APPROVED by human: would delete {path} (nothing was deleted)."
    if isinstance(answer, AcceptedElicitation):
        return f"DENIED by human (box left unticked): {path} kept."
    return f"BLOCKED: human action was '{answer.action}': {path} kept."


if __name__ == "__main__":
    mcp.run("stdio")
