"""A generic MCP client"""

import time
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

from backend.util.tracing import current_trace


class MCPClient:
    def __init__(self, url: str, headers: dict[str, str] | None = None, auth=None, name: str | None = None):
        transport = StreamableHttpTransport(url=url, headers=headers, auth=auth)
        self.url = url
        # Nur fuer die Zuordnung im Trace.
        self.name = name or url
        self.client = Client(transport)

    async def list_tools(self) -> list[dict]:
        """Tool-Definitions, including schema."""
        async with self.client:
            tools = await self.client.list_tools()
            return [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.inputSchema,
                }
                for t in tools
            ]

    async def call_tool(self, name: str, arguments: dict[str, Any]):
        trace = current_trace()
        started = time.perf_counter()

        try:
            async with self.client:
                result = await self.client.call_tool(name, arguments)
                content = result.content
        except Exception as exc:
            if trace is not None:
                trace.add_tool_call(
                    server=self.name,
                    tool=name,
                    parameters=arguments,
                    duration_seconds=round(time.perf_counter() - started, 3),
                    error=f"{type(exc).__name__}: {exc}",
                )
            raise

        if trace is not None:
            trace.add_tool_call(
                server=self.name,
                tool=name,
                parameters=arguments,
                result=content,
                duration_seconds=round(time.perf_counter() - started, 3),
            )

        return content
