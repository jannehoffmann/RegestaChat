from collections.abc import AsyncIterator
from typing import Literal, TypedDict
from langchain_ollama import ChatOllama
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
import os
from pathlib import Path
from dotenv import load_dotenv

# Skript für die Kommunikation mit dem LLM über die Ollama-API.
BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

MODEL_NAME = os.getenv("MODEL_NAME", "qwen3:8b")

# Steuert, ob das Modell seinen Denkprozess (Reasoning) ausgeben soll. Modelle ohne
# Thinking-Unterstützung (z. B. llama3.2) müssen dies über REASONING_ENABLED=false deaktivieren,
# da Ollama sonst einen Fehler zurückgibt.
REASONING_ENABLED = os.getenv("REASONING_ENABLED", "true").lower() in {"1", "true", "yes", "on"}

# Typdefinition für Nachrichten, die an das LLM gesendet werden. Jede Nachricht hat eine Rolle (system, user oder assistant) und den Inhalt der Nachricht.
class Message(TypedDict):
    role: Literal["system", "user", "assistant"]
    content: str

# Typdefinition für die gestreamten Chunks. "reasoning" enthält den Denkprozess des Modells,
# "content" die eigentliche Antwort.
class StreamChunk(TypedDict):
    type: Literal["reasoning", "content"]
    text: str

# Asynchrone Funktion, die eine Liste von Nachrichten an das LLM sendet und die Antwort in Form eines asynchronen Iterators von Chunks zurückgibt.
# Über den Parameter reasoning kann das Reasoning pro Aufruf ein- oder ausgeschaltet werden; ohne Angabe gilt REASONING_ENABLED.
async def stream_chat(
    messages: list[Message],
    *,
    reasoning: bool | None = None,
) -> AsyncIterator[StreamChunk]:
    if reasoning is None:
        reasoning = REASONING_ENABLED

    # Initialisierung des ChatOllama-Modells mit dem in der .env-Datei angegebenen Modellnamen.
    llm = ChatOllama(model=MODEL_NAME, reasoning=reasoning)

    langchain_messages = []

    # Konvertierung der Nachrichten in das Format, das von LangChain erwartet wird (SystemMessage, HumanMessage, AIMessage).
    for message in messages:
        if message["role"] == "system":
            langchain_messages.append(SystemMessage(message["content"]))
        elif message["role"] == "assistant":
            langchain_messages.append(AIMessage(message["content"]))
        else:
            langchain_messages.append(HumanMessage(message["content"]))

    # Asynchrone Iteration über die vom LLM gestreamten Antworten.
    async for chunk in llm.astream(langchain_messages):
        # Der Denkprozess wird von ChatOllama getrennt in additional_kwargs abgelegt.
        reasoning_text = chunk.additional_kwargs.get("reasoning_content")
        if isinstance(reasoning_text, str) and reasoning_text:
            yield {"type": "reasoning", "text": reasoning_text}

        if isinstance(chunk.content, str):
            if chunk.content:
                yield {"type": "content", "text": chunk.content}
        elif isinstance(chunk.content, list):
            for block in chunk.content:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    yield {"type": "content", "text": block["text"]}