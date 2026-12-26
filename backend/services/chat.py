from collections.abc import AsyncIterator

from backend.clients.llm import stream_chat
from backend.clients.tools import call_tool
from backend.models import ChatStreamEvent, Message, RegestaSource, SourcesEvent, ToolCall, ToolCallEvent
from backend.util.mapping_utils import blocks_to_text, extract_regesta_sources, select_cited_sources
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

    Regeln für Quellen und Recherche:
    - Registereinträge (`find_register_entry`, `get_entity_details`) dienen primär der Suche und Orientierung.
    - Belege deine Antwort nach Möglichkeit immer mit konkreten Regesten (über `search_register`, `search_regesta` oder `get_regesta_detail`) und nenne deren Identifier (z. B. `Chmel n. 2775`) als Quelle.
    - Falls eine Information ausschließlich in einem Registereintrag steht und sich durch kein Regest belegen lässt, gib den Registereintrag explizit als Quelle an.

    Schema der Datenbank:
    {schema}"""

    messages: list[Message] = [
        Message(role="system", content=SYSTEM_PROMPT.format(schema=schema)),
        Message(role="user", content=question),
    ]
    seen_regesta: dict[str, RegestaSource] = {}
    opened_regesta: list[str] = []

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
                    for src in extract_regesta_sources(call["name"], content):
                        ident = src["identifier"]
                        existing = seen_regesta.get(ident)
                        if existing is None:
                            seen_regesta[ident] = src
                        else:
                            for key in ("date", "label", "url"):
                                if src.get(key) and not existing.get(key):
                                    existing[key] = src[key]
                        if call["name"] == "get_regesta_detail":
                            opened_regesta.append(ident)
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

        sources = select_cited_sources(seen_regesta, opened_regesta, trace.final_answer)
        if sources:
            trace.sources = list(sources)
            yield SourcesEvent(type="sources", sources=sources)

    except Exception as exc:
        trace.error = {"type": type(exc).__name__, "message": str(exc)}
        raise
    finally:
        try:
            trace.write()
        except Exception:
            pass
