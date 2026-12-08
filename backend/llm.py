from collections.abc import AsyncIterator
from typing import Literal, TypedDict
from langchain_openai import ChatOpenAI
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
import os
from pathlib import Path
from dotenv import load_dotenv

# Skript für die Kommunikation mit dem LLM über die Ollama-API.
BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")

MODEL_NAME = os.getenv("MODEL_NAME", "qwen3:8b")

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
async def stream_chat(messages: list[Message]) -> AsyncIterator[StreamChunk]:
    reasoning = {
        "effort": "medium",  # 'low', 'medium', or 'high'
        "summary": "auto",  # 'detailed', 'auto', or None
    }
    
    llm = ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", "llama3.2"),
        api_key=os.getenv("OPENAI_API_KEY", "ollama"),
        base_url=os.getenv("OPENAI_BASE_URL", "http://localhost:11434/v1"),
        reasoning=reasoning
    )
    
    langchain_messages = []

    # Konvertierung der Nachrichten in das Format, das von LangChain erwartet wird (SystemMessage, HumanMessage, AIMessage).
    for message in messages:
        if message["role"] == "system":
            langchain_messages.append(SystemMessage(message["content"]))
        elif message["role"] == "assistant":
            langchain_messages.append(AIMessage(message["content"]))
        else:
            langchain_messages.append(HumanMessage(message["content"]))

    # Asynchrone Iteration über die vom LLM gestreamten Antworten, Debug-Ausgabe der empfangenen Chunks
    # sowie Typprüfung und Weiterleitung von Reasoning- und Inhalts-Chunks an den Aufrufer.
    # Bei deaktiviertem Reasoning ist chunk.content ein String, der direkt als Content weitergegeben wird;
    # bei aktivem Reasoning ist chunk.content eine Liste, aus der bei type == "reasoning" der
    # Denkprozess (summary_text) und bei type == "text" die eigentliche Antwort extrahiert wird.
    async for chunk in llm.astream(langchain_messages):
        print(f"Received chunk: {chunk}")
        if isinstance(chunk.content, str) and chunk.content:
            yield {"type": "content", "text": chunk.content}
        if isinstance(chunk.content, list) and chunk.content:
            first_block = chunk.content[0]
            if isinstance(first_block, dict) and first_block.get("type") == "reasoning":
                summary_list = first_block.get("summary")
                if isinstance(summary_list, list) and summary_list:
                    first_summary = summary_list[0]
                    if isinstance(first_summary, dict) and first_summary.get("type") == "summary_text":
                        text = first_summary.get("text")
                        yield {"type": "reasoning", "text": text}
            if isinstance(first_block, dict) and first_block.get("type") == "text":
                text = first_block.get("text")
                yield {"type": "content", "text": text}