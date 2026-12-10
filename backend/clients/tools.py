from typing import Any

from backend.clients.mcp import MCPClient
from backend.clients.neo4j_mcp import neo4j_mcp
from backend.clients.regesta_mcp import regesta_mcp

CLIENTS: list[MCPClient] = [neo4j_mcp, regesta_mcp]

HIDDEN_TOOLS = {"write-cypher", "get-schema"}

_routing: dict[str, MCPClient] = {}


async def collect_tools() -> list[dict]:
    """Collection of all tools across all clients"""
    _routing.clear()
    tools: list[dict] = []

    for client in CLIENTS:
        for tool in await client.list_tools():
            if tool["name"] in HIDDEN_TOOLS:
                continue
            if tool["name"] in _routing:
                raise ValueError(
                    f"Tool-Name {tool['name']!r} offered by multiple servers."
                )
            _routing[tool["name"]] = client
            tools.append(tool)

    return tools


async def call_tool(name: str, arguments: dict[str, Any]):
    client = _routing.get(name)
    if client is None:
        raise ValueError(f"unknown tool: {name!r}")
    return await client.call_tool(name, arguments)

def to_llm_tools(mcp_tools: list[dict]) -> list[dict]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t["description"],
                "parameters": t["inputSchema"],
            },
        }
        for t in mcp_tools
    ]