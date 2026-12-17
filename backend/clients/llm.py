import time
from collections.abc import AsyncIterator
from typing import Any

from langchain_openai import ChatOpenAI
from langchain_core.messages import BaseMessageChunk

from backend.clients.tools import to_llm_tools
from backend.models import LLMStreamEvent, Message, StreamChunk, ToolCall, ToolCallsChunk
from backend.util.mapping_utils import to_langchain
from backend.util.tracing import current_trace

from backend.config import (
    OPENAI_MODEL_NAME,
    OPENAI_API_KEY,
    OPENAI_BASE_URL,
    REASONING_ENABLED,
)


def _extract_tokens(
    usage: dict[str, Any] | None,
    metadata: dict[str, Any],
) -> dict[str, int] | None:
    """Token-Zahlen aus LangChain- oder Ollama-Feldern lesen."""
    if usage:
        input_tokens = usage.get("input_tokens")
        output_tokens = usage.get("output_tokens")
        total_tokens = usage.get("total_tokens")
    else:
        input_tokens = metadata.get("prompt_eval_count")
        output_tokens = metadata.get("eval_count")
        total_tokens = None

    if input_tokens is None and output_tokens is None:
        return None

    input_tokens = int(input_tokens or 0)
    output_tokens = int(output_tokens or 0)

    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": int(total_tokens) if total_tokens is not None else input_tokens + output_tokens,
    }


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
    base_llm = ChatOpenAI(
        model=OPENAI_MODEL_NAME,
        base_url=OPENAI_BASE_URL,
        api_key=OPENAI_API_KEY,
        stream_usage=True,
    )
    llm = base_llm.bind_tools(to_llm_tools(tools)) if tools else base_llm

    langchain_messages = to_langchain(messages)

    trace = current_trace()
    started = time.perf_counter()
    reasoning_log = ""
    content_log = ""
    tokens: dict[str, int] | None = None
    response_metadata: dict[str, Any] = {}
    full_chunk: BaseMessageChunk | None = None
    tool_calls: list[ToolCall] = []
    error: str | None = None

    try:
        async for chunk in llm.astream(langchain_messages):
            full_chunk = chunk if full_chunk is None else full_chunk + chunk

            if getattr(chunk, "response_metadata", None):
                response_metadata.update(chunk.response_metadata)

            chunk_tokens = _extract_tokens(
                getattr(chunk, "usage_metadata", None),
                response_metadata,
            )
            if chunk_tokens:
                tokens = chunk_tokens

            reasoning_text = chunk.additional_kwargs.get("reasoning_content")
            if isinstance(reasoning_text, str) and reasoning_text:
                reasoning_log += reasoning_text
                yield StreamChunk(type="reasoning", text=reasoning_text)

            if isinstance(chunk.content, str):
                if chunk.content:
                    content_log += chunk.content
                    yield StreamChunk(type="content", text=chunk.content)
            elif isinstance(chunk.content, list):
                for block in chunk.content:
                    if not isinstance(block, dict):
                        continue

                    block_type = block.get("type")

                    if block_type == "text":
                        text = block.get("text")
                        if isinstance(text, str) and text:
                            content_log += text
                            yield StreamChunk(type="content", text=text)

                    elif block_type in {"reasoning", "thinking"}:
                        text = block.get(block_type) or block.get("text")
                        if isinstance(text, str) and text:
                            reasoning_log += text
                            yield StreamChunk(type="reasoning", text=text)

        tool_calls = getattr(full_chunk, "tool_calls", None) or []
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
