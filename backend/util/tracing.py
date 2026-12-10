from __future__ import annotations

import json
import os
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.config import BASE_DIR

_trace_dir = Path(os.getenv("TRACE_DIR") or "traces")
TRACE_DIR = _trace_dir if _trace_dir.is_absolute() else BASE_DIR / _trace_dir

TRACE_ENABLED = os.getenv("TRACE_ENABLED", "true").lower() in {"1", "true", "yes", "on"}



def _jsonable(value: Any, _depth: int = 0) -> Any:
    if _depth > 12:
        return repr(value)

    if value is None or isinstance(value, (bool, int, float, str)):
        return value

    if isinstance(value, dict):
        return {str(key): _jsonable(item, _depth + 1) for key, item in value.items()}

    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item, _depth + 1) for item in value]

    # Pydantic-Modelle (z. B. TextContent des MCP-Clients)
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        try:
            return _jsonable(dump(mode="json"), _depth + 1)
        except Exception:
            try:
                return _jsonable(dump(), _depth + 1)
            except Exception:
                pass

    if isinstance(value, (datetime,)):
        return value.isoformat()

    if isinstance(value, Path):
        return str(value)

    return repr(value)


class Trace:
    def __init__(self, question: str):
        self.id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:8]}"
        self.question = question
        self.started_at = datetime.now(timezone.utc)
        self._start_perf = time.perf_counter()
        self.steps: list[dict[str, Any]] = []
        self.final_answer: str = ""
        self.error: dict[str, Any] | None = None
        self.path: Path | None = None

    # --- Aufzeichnen einzelner Schritte -------------------------------------

    def add_llm_call(
        self,
        *,
        label: str,
        model: str,
        reasoning_enabled: bool,
        messages: list[dict[str, Any]],
        reasoning: str,
        content: str,
        tokens: dict[str, int | None],
        response_metadata: dict[str, Any] | None = None,
        duration_seconds: float | None = None,
        error: str | None = None,
    ) -> None:
        self.steps.append(
            {
                "step": len(self.steps) + 1,
                "type": "llm_call",
                "label": label,
                "model": model,
                "reasoning_enabled": reasoning_enabled,
                "messages": _jsonable(messages),
                "reasoning": reasoning,
                "content": content,
                "tokens": _jsonable(tokens),
                "response_metadata": _jsonable(response_metadata or {}),
                "duration_seconds": duration_seconds,
                "error": error,
            }
        )

    def add_tool_call(
        self,
        *,
        server: str,
        tool: str,
        parameters: dict[str, Any],
        result: Any = None,
        duration_seconds: float | None = None,
        error: str | None = None,
    ) -> None:
        self.steps.append(
            {
                "step": len(self.steps) + 1,
                "type": "tool_call",
                "server": server,
                "tool": tool,
                "parameters": _jsonable(parameters),
                "result": _jsonable(result),
                "duration_seconds": duration_seconds,
                "error": error,
            }
        )

    # --- Auswertung ---------------------------------------------------------

    def token_totals(self) -> dict[str, int]:
        totals = {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
        for step in self.steps:
            if step["type"] != "llm_call":
                continue
            for key in totals:
                value = step["tokens"].get(key)
                if isinstance(value, int):
                    totals[key] += value
        return totals

    def readable_reasoning(self) -> str:
        parts = []
        for step in self.steps:
            if step["type"] == "llm_call" and step["reasoning"].strip():
                parts.append(f"[{step['label']}]\n{step['reasoning'].strip()}")
        return "\n\n".join(parts)

    def to_dict(self) -> dict[str, Any]:
        finished_at = datetime.now(timezone.utc)
        return {
            "trace_id": self.id,
            "question": self.question,
            "started_at": self.started_at.isoformat(),
            "finished_at": finished_at.isoformat(),
            "duration_seconds": round(time.perf_counter() - self._start_perf, 3),
            "tokens": self.token_totals(),
            "reasoning": self.readable_reasoning(),
            "tool_calls": [step for step in self.steps if step["type"] == "tool_call"],
            "llm_calls": [step for step in self.steps if step["type"] == "llm_call"],
            "steps": self.steps,
            "final_answer": self.final_answer,
            "error": self.error,
        }

    def write(self) -> Path | None:
        if not TRACE_ENABLED:
            return None

        TRACE_DIR.mkdir(parents=True, exist_ok=True)
        path = TRACE_DIR / f"{self.id}.json"
        path.write_text(
            json.dumps(self.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        self.path = path
        return path

_current_trace: ContextVar[Trace | None] = ContextVar("current_trace", default=None)


def start_trace(question: str) -> Trace:
    trace = Trace(question)
    _current_trace.set(trace)
    return trace


def current_trace() -> Trace | None:
    return _current_trace.get()
