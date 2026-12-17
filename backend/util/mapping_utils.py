import json
from collections.abc import Sequence
from typing import Any

from mcp.types import ContentBlock

from backend.models import Message


def to_openai_messages(messages: list[Message]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    for m in messages:
        role = m["role"]

        if role in {"system", "user"}:
            out.append({"role": role, "content": m["content"]})
        elif role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m["content"]}
            tool_calls = m.get("tool_calls")
            if tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {
                            "name": tc["name"],
                            "arguments": json.dumps(tc["args"], ensure_ascii=False),
                        },
                    }
                    for tc in tool_calls
                ]
            out.append(msg)
        elif role == "tool":
            out.append({
                "role": "tool",
                "content": m["content"],
                "tool_call_id": m["tool_call_id"],
            })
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