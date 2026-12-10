"""Verbindung zum eigenen MCP-Server aus mcp_server/server.py (Port 8081)."""

import backend.config as config
from backend.clients.mcp import MCPClient

regesta_mcp = MCPClient(name="regesta-tools", url=config.REGESTA_MCP_URL)
