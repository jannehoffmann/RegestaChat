from __future__ import annotations

from typing import TypedDict, Literal, Any, Required

from pydantic import BaseModel


#Returns a streaming response to support UX
class ChatRequest(BaseModel):
    message: str

class CypherRequest(BaseModel):
    query: str

class CypherResponse(BaseModel):
    query: str
    result: dict | list | str | None

class Message(TypedDict, total=False):
    role: Required[Literal["system", "user", "assistant", "tool"]]
    content: Required[str]
    tool_calls: list[ToolCall]
    tool_call_id: str

class StreamChunk(TypedDict):
    type: Literal["reasoning", "content"]
    text: str

class ToolCall(TypedDict):
    name: str
    args: dict[str, Any]
    id: str


class Decision(TypedDict):
    content: str
    tool_calls: list[ToolCall]