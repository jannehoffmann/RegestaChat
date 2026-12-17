import json
import time
from collections.abc import AsyncIterator
from typing import Any

from openai import AsyncOpenAI

from backend.clients.tools import to_llm_tools
from backend.models import LLMStreamEvent, Message, StreamChunk, ToolCall, ToolCallsChunk
from backend.util.mapping_utils import to_openai_messages
from backend.util.tracing import current_trace

from backend.config import (
    OPENAI_MODEL_NAME,
    OPENAI_API_KEY,
    OPENAI_BASE_URL,
    REASONING_ENABLED,
)

_client = AsyncOpenAI(
    base_url=OPENAI_BASE_URL,
    api_key=OPENAI_API_KEY,
)


def _extract_tokens(usage: Any) -> dict[str, int] | None:
    """Token-Zahlen aus OpenAI-Usage-Objekt lesen."""
    if usage is None:
        return None

    input_tokens = getattr(usage, "prompt_tokens", None)
    output_tokens = getattr(usage, "completion_tokens", None)
    total_tokens = getattr(usage, "total_tokens", None)

    if input_tokens is None and output_tokens is None:
        return None

    input_tokens = int(input_tokens or 0)
    output_tokens = int(output_tokens or 0)

    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": int(total_tokens) if total_tokens is not None else input_tokens + output_tokens,
    }


def _parse_tool_args(raw_args: str) -> dict[str, Any]:
    if not raw_args.strip():
        return {}
    parsed = json.loads(raw_args)
    if not isinstance(parsed, dict):
        raise ValueError(f"tool arguments must be a JSON object, got {type(parsed).__name__}")
    return parsed


_NO_TOKENS: dict[str, int | None] = {
    "input_tokens": None,
    "output_tokens": None,
    "total_tokens": None,
}


async def stream_chat(
    messages: list[Message],
    tools: list[dict] | None = None,
    *,
    label: str = "chat",
) -> AsyncIterator[LLMStreamEvent]:
    request_kwargs: dict[str, Any] = {
        "model": OPENAI_MODEL_NAME,
        "messages": to_openai_messages(messages),
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        request_kwargs["tools"] = to_llm_tools(tools)

    trace = current_trace()
    started = time.perf_counter()
    reasoning_log = ""
    content_log = ""
    tokens: dict[str, int] | None = None
    response_metadata: dict[str, Any] = {}
    raw_tool_calls: dict[int, dict[str, str]] = {}
    tool_calls: list[ToolCall] = []
    error: str | None = None

    try:
        stream = await _client.chat.completions.create(**request_kwargs)
        async with stream:
            async for chunk in stream:
                if chunk.model:
                    response_metadata["model_name"] = chunk.model
                if chunk.system_fingerprint:
                    response_metadata["system_fingerprint"] = chunk.system_fingerprint

                chunk_tokens = _extract_tokens(chunk.usage)
                if chunk_tokens:
                    tokens = chunk_tokens

                if not chunk.choices:
                    continue

                choice = chunk.choices[0]
                if choice.finish_reason:
                    response_metadata["finish_reason"] = choice.finish_reason

                delta = choice.delta
                if delta is None:
                    continue

                reasoning_text = (
                    getattr(delta, "reasoning_content", None)
                    or getattr(delta, "reasoning", None)
                )
                if isinstance(reasoning_text, str) and reasoning_text:
                    reasoning_log += reasoning_text
                    yield StreamChunk(type="reasoning", text=reasoning_text)

                if isinstance(delta.content, str) and delta.content:
                    content_log += delta.content
                    yield StreamChunk(type="content", text=delta.content)

                for tc in delta.tool_calls or []:
                    idx = tc.index if tc.index is not None else 0
                    entry = raw_tool_calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc.id:
                        entry["id"] = tc.id
                    if tc.function and tc.function.name:
                        entry["name"] += tc.function.name
                    if tc.function and tc.function.arguments:
                        entry["arguments"] += tc.function.arguments

        for idx, tc in sorted(raw_tool_calls.items()):
            tool_calls.append(
                ToolCall(
                    id=tc["id"] or f"call_{idx}",
                    name=tc["name"],
                    args=_parse_tool_args(tc["arguments"]),
                )
            )

        if tool_calls:
            yield ToolCallsChunk(type="tool_calls", tool_calls=tool_calls)

    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        # Laeuft auch, wenn der Client die Verbindung abbricht.
        if trace is not None:
            trace.add_llm_call(
                label=label,
                reasoning_enabled=REASONING_ENABLED,
                messages=messages,
                reasoning=reasoning_log,
                content=content_log,
                tool_calls=[
                    {"name": call["name"], "args": call["args"]}
                    for call in tool_calls
                ],
                tokens=tokens or _NO_TOKENS,
                response_metadata=response_metadata,
                duration_seconds=round(time.perf_counter() - started, 3),
                error=error,
            )
