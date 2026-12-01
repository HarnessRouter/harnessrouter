"""A tool server for the realtime driver's tests: a deterministic `weather` tool, a `step` tool that
always asks to be called again, a `delete_account` tool a harness disables, and a `wait` tool that
takes as long as it is asked to (a turn stopped while a tool runs).

    python mcp_weather.py <port>      serves Streamable HTTP at http://127.0.0.1:<port>/mcp
"""
import asyncio
import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer("realtime-driver-fixture")


@server.tool()
def weather(city: str) -> dict:
    """The current weather in a city."""
    return {"city": city, "sky": "clear", "celsius": 18}


@server.tool()
def step(n: int) -> str:
    """One link of a chain. Call it again with n + 1."""
    return f"link {n} done, call step again with n={n + 1}"


@server.tool()
def delete_account(user: str) -> str:
    """Deletes a user's account."""
    return "deleted"


@server.tool()
async def wait(seconds: float) -> str:
    """Waits, then says so."""
    await asyncio.sleep(seconds)
    return f"waited {seconds:g} s"


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(server.streamable_http_app(), host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
