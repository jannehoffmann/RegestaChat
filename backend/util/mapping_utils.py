from typing import Sequence

from langchain_core.messages import BaseMessage, SystemMessage, HumanMessage, AIMessage, ToolMessage
from mcp.types import ContentBlock

from backend.models import Message


def to_langchain(messages: list[Message]) -> list[BaseMessage]:
    out: list[BaseMessage] = []

    for m in messages:
        role = m["role"]

        if role == "system":
            out.append(SystemMessage(m["content"]))
        elif role == "user":
            out.append(HumanMessage(m["content"]))
        elif role == "assistant":
            out.append(AIMessage(m["content"], tool_calls=m.get("tool_calls", [])))
        elif role == "tool":
            out.append(ToolMessage(m["content"], tool_call_id=m["tool_call_id"]))
        else:
            raise ValueError(f"unknown role: {role!r}")

    return out

def blocks_to_text(blocks: Sequence[ContentBlock] | None) -> str:
    if not blocks:
        return ""

    parts: list[str] = []

    for block in blocks:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
        else:
            parts.append(block.model_dump_json())

    return "\n".join(parts)