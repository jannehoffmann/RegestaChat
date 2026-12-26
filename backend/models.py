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


class ToolCallsChunk(TypedDict):
    type: Literal["tool_calls"]
    tool_calls: list[ToolCall]


class ToolCallEvent(TypedDict):
    type: Literal["tool_call"]
    name: str
    args: dict[str, Any]


class RegestaSource(TypedDict, total=False):
    identifier: Required[str]
    date: str | None
    label: str | None
    url: str | None


class SourcesEvent(TypedDict):
    type: Literal["sources"]
    sources: list[RegestaSource]


LLMStreamEvent = StreamChunk | ToolCallsChunk
ChatStreamEvent = StreamChunk | ToolCallEvent | SourcesEvent