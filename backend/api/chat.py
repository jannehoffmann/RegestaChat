from __future__ import annotations

import json

from fastapi import HTTPException, APIRouter, Request, Depends
from fastapi.responses import StreamingResponse

from backend.models import ChatRequest
from backend.services.chat import stream_response

router = APIRouter()

def get_tools(request: Request) -> list[dict]:
    return request.app.state.tools

def get_schema_text(request: Request) -> str:
    return request.app.state.schema

@router.post("/chat")
async def chat(
        body: ChatRequest,
        tools: list[dict] = Depends(get_tools),
        schema: str = Depends(get_schema_text)
):
    return StreamingResponse(
        stream_chunks(body.message, tools, schema),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )

async def stream_chunks(message: str, tools: list[dict], schema):
    async for chunk in stream_response(message, tools, schema):
        yield f"data: {json.dumps(chunk, ensure_ascii=False)}\n\n"

@router.get("/health")
async def health():
    return {"status": "ok"}
