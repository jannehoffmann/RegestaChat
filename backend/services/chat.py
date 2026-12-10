from typing import Any, AsyncGenerator

from backend.clients.llm import  Message
from backend.clients.tools import call_tool
from backend.util.tracing import start_trace
from backend.clients.llm import stream_chat
from backend.clients.llm import decide
from backend.models import StreamChunk
from backend.util.mapping_utils import blocks_to_text

MAX_STEPS = 5

async def stream_response(question: str, tools: list[dict], schema: str ) -> AsyncGenerator[
    dict[str, str | dict[str, Any]] | StreamChunk, Any]:
    trace = start_trace(question)

    SYSTEM_PROMPT = """Du bist ein Assistent für mittelalterliche Regesten.
    Beantworte Fragen ausschließlich anhand der Graph-Datenbank.
    Antworte auf Deutsch.

    Schema der Datenbank:
    {schema}"""

    messages: list[Message] = \
        [
            Message(role="system", content=SYSTEM_PROMPT.format(schema=schema)),
            Message(role="user", content=question),
        ]

    try:
        for _ in range(MAX_STEPS):
            result = await decide(messages, tools)
            tool_calls = result["tool_calls"]
            if not tool_calls:
                break

            messages.append({"role": "assistant", "content": result["content"] or "", "tool_calls": tool_calls})

            for call in tool_calls:
                yield {"type": "tool_call", "name": call["name"], "args": call["args"]}

                try:
                    output = await call_tool(call["name"], call["args"])
                    content = blocks_to_text(output)
                except Exception as exc:
                    content = f"error while execution: {type(exc).__name__}: {exc}"

                messages.append({
                    "role": "tool",
                    "content": content,
                    "tool_call_id": call["id"],
                })
        async for chunk in stream_chat(messages, tools):
            if chunk["type"] == "content":
                trace.final_answer += chunk["text"]
            yield chunk


    except Exception as exc:
        trace.error = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        try:
            trace.write()
        except Exception:
            pass
