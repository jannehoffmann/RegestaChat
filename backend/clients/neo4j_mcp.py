"""Konfigurierte Verbindung zum Neo4j-MCP-Server (Container auf Port 8080)."""

import httpx

import backend.config as config
from backend.clients.mcp import MCPClient

neo4j_mcp = MCPClient(
    name="neo4j-mcp",
    url=config.MCP_URL,
    headers={"X-Neo4j-MCP-URI": config.NEO4J_URI},
    auth=httpx.BasicAuth(config.NEO4J_USER, config.NEO4J_PASSWORD),
)


async def get_schema():
    """NO MODEL-TOOL, only use to get schema for system prompt"""
    return await neo4j_mcp.call_tool("get-schema", {})
