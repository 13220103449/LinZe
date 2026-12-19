import asyncio
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def smoke():
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "linze.mcp_server"]
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        assert [t.name for t in (await session.list_tools()).tools] == ["plan_task"]
        reply = await session.call_tool("plan_task", {"goal": "website"})
        assert not reply.isError and "web" in reply.content[0].text
        print("MCP stdio OK")


asyncio.run(smoke())
