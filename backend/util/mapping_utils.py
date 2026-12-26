import json
import re
from collections.abc import Sequence
from typing import Any

from mcp.types import ContentBlock

from backend.models import Message, RegestaSource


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


_LIST_ENTRY_RE = re.compile(
    r"^▸\s*Identifier:\s*(?P<identifier>.+?)\s*\|\s*Datum \(Kopfzeile\):\s*(?P<date>.+?)(?:\s*\|\s*Normdaten \(Hilfsangabe\):\s*.+?)?(?:\s*\|\s*Kopfzeile:\s*(?P<label>.+?))?$"
)
_URL_RE = re.compile(r"\bURL:\s*(https?://\S+)")
_DETAIL_HEADER_RE = re.compile(r"^#\s+(.+)$")
_DETAIL_FIELD_RE = re.compile(r"^\*\*(.+?):\*\*\s*(.+)$")


def _clean_opt(value: str | None) -> str | None:
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned or cleaned in {"–", "-", "unbekannt", "o.D."}:
        return None
    return cleaned


def _parse_regesta_list_text(text: str) -> list[RegestaSource]:
    sources: list[RegestaSource] = []
    current: RegestaSource | None = None

    for line in text.splitlines():
        header = _LIST_ENTRY_RE.match(line.strip())
        if header:
            if current is not None:
                sources.append(current)
            identifier = _clean_opt(header.group("identifier"))
            if not identifier:
                current = None
                continue
            current = RegestaSource(
                identifier=identifier,
                date=_clean_opt(header.group("date")),
                label=_clean_opt(header.group("label")),
                url=None,
            )
            continue

        if current is not None:
            url_match = _URL_RE.search(line)
            if url_match:
                current["url"] = url_match.group(1).strip()

    if current is not None:
        sources.append(current)
    return sources


def _parse_regesta_detail_text(text: str) -> list[RegestaSource]:
    lines = text.splitlines()
    if not lines:
        return []

    first_match = _DETAIL_HEADER_RE.match(lines[0].strip())
    if not first_match:
        return []

    identifier = _clean_opt(first_match.group(1))
    if not identifier:
        return []

    fields: dict[str, str] = {}
    for line in lines[1:15]:
        m = _DETAIL_FIELD_RE.match(line.strip())
        if m:
            fields[m.group(1)] = m.group(2).strip()

    return [
        RegestaSource(
            identifier=identifier,
            date=_clean_opt(fields.get("Datum (Kopfzeile, maßgeblich)")),
            label=_clean_opt(fields.get("Kopfzeile")),
            url=_clean_opt(fields.get("URL")),
        )
    ]


def _parse_regesta_json_text(text: str) -> list[RegestaSource]:
    stripped = text.strip()
    if not stripped or stripped[0] not in "[{":
        return []
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return []

    rows = data if isinstance(data, list) else [data]
    sources: list[RegestaSource] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        identifier = _clean_opt(
            row.get("identifier") or row.get("r.identifier")
        )
        if not identifier:
            continue
        sources.append(
            RegestaSource(
                identifier=identifier,
                date=_clean_opt(row.get("date") or row.get("r.date")),
                label=_clean_opt(row.get("label") or row.get("r.label") or row.get("title")),
                url=_clean_opt(row.get("url") or row.get("r.url")),
            )
        )
    return sources


def extract_regesta_sources(tool_name: str, text: str) -> list[RegestaSource]:
    """Extrahiert strukturierte Regest-Quellen aus einer Tool-Antwort."""
    if not text:
        return []
    if tool_name in {"search_regesta", "search_register"}:
        return _parse_regesta_list_text(text)
    if tool_name in {"get_regesta_detail", "get_regesta_details"}:
        return _parse_regesta_detail_text(text)
    if tool_name == "read-cypher":
        return _parse_regesta_json_text(text)
    return []


def _citation_position(answer_norm: str, identifier: str) -> int | None:
    candidates = [
        " ".join(identifier.lower().split()),
        " ".join(identifier.replace("[", "").replace("]", "").lower().split()),
    ]
    best_pos: int | None = None
    for cand in candidates:
        if len(cand) < 4:
            continue
        pattern = r"(?<!\w)" + re.escape(cand) + r"(?!\w)"
        match = re.search(pattern, answer_norm)
        if match and (best_pos is None or match.start() < best_pos):
            best_pos = match.start()
    return best_pos


def select_cited_sources(
    seen: dict[str, RegestaSource],
    opened_ids: list[str],
    final_answer: str,
) -> list[RegestaSource]:
    """Waehlt die in der Antwort zitierten (oder per Detail-Tool geoeffneten) Regesten aus."""
    if not seen:
        return []

    answer_norm = " ".join(final_answer.lower().split())
    matched: list[tuple[int, RegestaSource]] = []
    for src in seen.values():
        pos = _citation_position(answer_norm, src["identifier"])
        if pos is not None:
            matched.append((pos, src))

    if matched:
        matched.sort(key=lambda item: item[0])
        return [src for _, src in matched]

    fallback: list[RegestaSource] = []
    for ident in opened_ids:
        if ident in seen and seen[ident] not in fallback:
            fallback.append(seen[ident])
    return fallback