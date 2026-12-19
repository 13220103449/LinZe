"""Optional local stdio integration. Exposes dry runs only."""

from mcp.server.fastmcp import FastMCP

from linze.core import run

server = FastMCP("LinZe")


@server.tool()
def plan_task(goal: str) -> dict:
    """Preview specialist assignments locally without calling any model or tools."""
    return run(goal)


if __name__ == "__main__":
    server.run(transport="stdio")
