from contextlib import asynccontextmanager

import backend.config  # noqa: F401  - laedt die .env
from fastapi import FastAPI

from backend.api.chat import router
from backend.clients.tools import collect_tools
from backend.clients.neo4j_mcp import get_schema
# API init

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.tools = await collect_tools()
    app.state.schema = await get_schema()
    yield

app = FastAPI(
    title="Regesta Chat Backend",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(router)
