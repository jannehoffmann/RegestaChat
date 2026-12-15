import os
from pathlib import Path

from dotenv import load_dotenv, find_dotenv

load_dotenv(find_dotenv())

BASE_DIR = Path(__file__).resolve().parent.parent

MODEL_NAME = os.getenv("MODEL_NAME", "qwen3:8b")

REASONING_ENABLED = os.getenv("REASONING_ENABLED", "true").lower() in {"1", "true", "yes", "on"}

MCP_URL = os.getenv("MCP_URL")
REGESTA_MCP_URL = os.getenv("REGESTA_MCP_URL", "http://localhost:8081/mcp")
NEO4J_URI = os.getenv("NEO4J_URI")
NEO4J_USER = os.getenv("NEO4J_USER")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

# tracing
_trace_dir = Path(os.getenv("TRACE_DIR") or "traces")
TRACE_DIR = _trace_dir if _trace_dir.is_absolute() else BASE_DIR / _trace_dir

TRACE_ENABLED = os.getenv("TRACE_ENABLED", "true").lower() in {"1", "true", "yes", "on"}