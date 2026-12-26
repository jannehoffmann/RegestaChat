import json

import httpx
import streamlit as st

# Frontend für die Regesta Chat-Anwendung mit Streamlit.
# Dieses Skript stellt die Benutzeroberfläche bereit, über die Benutzer Fragen stellen und Antworten vom Backend-Server erhalten können.

# Titel der Anwendung
st.title("Regesta Chat")


def render_sources(sources: list[dict], *, expanded: bool = False) -> None:
    if not sources:
        return
    with st.expander(f"Quellen ({len(sources)})", expanded=expanded):
        for src in sources:
            identifier = src.get("identifier") or "Unbekanntes Regest"
            url = src.get("url")
            date = src.get("date")
            label = f"[{identifier}]({url})" if url else f"`{identifier}`"
            suffix = f" – {date}" if date else ""
            st.markdown(f"- {label}{suffix}")


# Initialisierung des Chatverlaufs im Session State
if "messages" not in st.session_state:
    st.session_state.messages = []

# Anzeige des Chatverlaufs
for message in st.session_state.messages:
    with st.chat_message(message["role"]):
        # Der Denkprozess wird, sofern vorhanden, in einem zugeklappten Bereich angezeigt.
        if message.get("reasoning"):
            with st.expander("Denkprozess"):
                st.markdown(message["reasoning"])
        st.markdown(message["content"])
        render_sources(message.get("sources") or [])

# Eingabefeld für neue Nachrichten
prompt = st.chat_input("Frage stellen")

# Wenn der Benutzer eine Nachricht eingibt, wird sie an den Backend-Server gesendet und die Antwort wird gestreamt
if prompt:

    # Neue Nachricht des Benutzers zum Chatverlauf hinzufügen
    st.session_state.messages.append({
        "role": "user",
        "content": prompt,
    })

    # Anzeige der Benutzeranfrage im Chat
    with st.chat_message("user"):
        st.markdown(prompt)

    # Platzhalter für Denkprozess, Antwort und Quellen des Assistenten
    reasoning = ""
    answer = ""
    sources: list[dict] = []

    # Streaming der Antwort vom Backend-Server
    with st.chat_message("assistant"):
        reasoning_placeholder = st.empty()
        answer_placeholder = st.empty()
        sources_placeholder = st.empty()

        # Streaming der Antwort vom Backend-Server (Endpunkt: /chat)
        with httpx.stream(
            "POST",
            "http://127.0.0.1:8000/chat",
            json={"message": prompt},
            timeout=120,
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue

                # Jeder Chunk ist ein JSON-Objekt mit "type":
                #   "reasoning" / "content" -> enthält "text"
                #   "tool_call"             -> enthält "name" und "args"
                #   "sources"               -> enthält "sources" (Liste von Regest-Quellen)
                chunk = json.loads(line.removeprefix("data:").strip())
                chunk_type = chunk.get("type")

                if chunk_type == "reasoning":
                    reasoning += chunk["text"]
                    with reasoning_placeholder.container():
                        with st.expander("Denkprozess", expanded=False):
                            st.markdown(reasoning)
                elif chunk_type == "content":
                    answer += chunk["text"]
                    answer_placeholder.markdown(answer)
                elif chunk_type == "tool_call":
                    # Interner Tool-Aufruf des Modells: kurz sichtbar machen,
                    # aber nicht als Antworttext behandeln.
                    st.caption(f"🔧 Tool: `{chunk['name']}` {chunk['args']}")
                elif chunk_type == "sources":
                    sources = chunk.get("sources") or []
                    with sources_placeholder.container():
                        render_sources(sources, expanded=False)

    # Nach dem Streaming wird die vollständige Antwort des Assistenten zum Chatverlauf hinzugefügt
    st.session_state.messages.append({
        "role": "assistant",
        "content": answer,
        "reasoning": reasoning,
        "sources": sources,
    })