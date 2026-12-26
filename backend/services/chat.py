from collections.abc import AsyncIterator

from backend.clients.llm import stream_chat
from backend.clients.tools import call_tool
from backend.models import ChatStreamEvent, Message, ToolCall, ToolCallEvent
from backend.util.mapping_utils import blocks_to_text
from backend.util.tracing import start_trace

MAX_STEPS = 5


async def stream_response(
    question: str,
    tools: list[dict],
    schema: str,
) -> AsyncIterator[ChatStreamEvent]:
    trace = start_trace(question)

    SYSTEM_PROMPT = """Du bist ein Assistent für mittelalterliche Regesten.
    Beantworte Fragen ausschließlich anhand der Graph-Datenbank.
    Antworte auf Deutsch.

    Schema der Datenbank:
    {schema}"""

    messages: list[Message] = [
        Message(role="system", content=SYSTEM_PROMPT.format(schema=schema)),
        Message(role="user", content=question),
    ]

    try:
        for step in range(MAX_STEPS):
            turn_content = ""
            tool_calls: list[ToolCall] = []

            async for event in stream_chat(messages, tools, label=f"step_{step + 1}"):
                if event["type"] == "tool_calls":
                    tool_calls = event["tool_calls"]
                    continue

                if event["type"] == "content":
                    turn_content += event["text"]
                yield event

            if not tool_calls:
                trace.final_answer = turn_content
                break

            messages.append({
                "role": "assistant",
                "content": turn_content,
                "tool_calls": tool_calls,
            })

            for call in tool_calls:
                yield ToolCallEvent(type="tool_call", name=call["name"], args=call["args"])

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
        else:
            messages.append(
                Message(
                    role="user",
                    content=(
                        "Du hast das Maximum an Tool-Aufrufen erreicht; weitere Tool-Aufrufe sind nicht mehr möglich. "
                        "Beantworte die ursprüngliche Frage jetzt abschließend auf Deutsch anhand der bisher gefundenen Informationen."
                    ),
                )
            )
            final_content = ""
            async for event in stream_chat(messages, tools=None, label="answer"):
                if event["type"] == "tool_calls":
                    continue

                if event["type"] == "content":
                    final_content += event["text"]
                yield event
            trace.final_answer = final_content

    except Exception as exc:
        trace.error = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        try:
            trace.write()
        except Exception:
            pass
