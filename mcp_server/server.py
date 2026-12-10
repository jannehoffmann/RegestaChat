from fastmcp import FastMCP

mcp = FastMCP("regesta-tools")


@mcp.tool
def ping() -> str:
    """placeholder tool"""
    return "pong"


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=8081)
