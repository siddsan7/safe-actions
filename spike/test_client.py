"""Automated side of the spike: a stdio client with and without an elicitation handler."""

import asyncio
import sys

from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError

PARAMS = StdioServerParameters(command=sys.executable, args=["spike/elicit_server.py"])


async def run(answer: dict | None, with_handler: bool) -> str:
    async def handler(context, params):  # type: ignore[no-untyped-def]
        print("  client got question:", params.message)
        if answer is None:
            return types.ElicitResult(action="cancel")
        return types.ElicitResult(action="accept", content=answer)

    async with stdio_client(PARAMS) as (r, w):
        kwargs = {"elicitation_callback": handler} if with_handler else {}
        async with ClientSession(r, w, **kwargs) as s:
            await s.initialize()
            try:
                res = await s.call_tool("fake_delete", {"path": "build/out.txt"})
            except MCPError as e:  # fail closed: no way to ask, so the server refuses
                return f"ERROR (nothing deleted): {e}"
            return res.content[0].text


async def main() -> None:
    for label, ans, h in [
        ("approve", {"approve": True}, True),
        ("untick", {"approve": False}, True),
        ("cancel", None, True),
        ("no elicitation support", None, False),
    ]:
        print(label, "->", await run(ans, h))


asyncio.run(main())
