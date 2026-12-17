import os
from typing import Any

import httpx
from dotenv import find_dotenv, load_dotenv
from fastmcp import FastMCP

load_dotenv(find_dotenv())

NEO4J_HTTP_URL = os.getenv("NEO4J_HTTP_URL", "http://localhost:7474").rstrip("/")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "")

ENTITY_TYPES: dict[str, str] = {
    "entity": "Entity",
    "person": "Person",
    "place": "Place",
    "thing": "Thing",
    "event": "Event",
    "legalact": "LegalAct",
    "legal_act": "LegalAct",
}

mcp = FastMCP("regesta-tools")


async def _run_cypher(
    statement: str,
    parameters: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    url = f"{NEO4J_HTTP_URL}/db/{NEO4J_DATABASE}/tx/commit"
    payload = {
        "statements": [
            {
                "statement": statement,
                "parameters": parameters or {},
            }
        ]
    }
    auth = httpx.BasicAuth(NEO4J_USER, NEO4J_PASSWORD) if NEO4J_USER else None

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(url, json=payload, auth=auth)
        response.raise_for_status()
        data = response.json()

    errors = data.get("errors") or []
    if errors:
        first = errors[0]
        raise RuntimeError(f"Neo4j error ({first.get('code')}): {first.get('message')}")

    results = data.get("results") or []
    if not results:
        return []

    columns = results[0].get("columns") or []
    rows = results[0].get("data") or []
    return [dict(zip(columns, item["row"])) for item in rows]


@mcp.tool
def ping() -> str:
    """placeholder tool"""
    return "pong"


@mcp.tool
async def find_entities(
    expr: str,
    type: str | None = None,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Findet Entitaeten vom optionalen Typ `type` mit dem Begriff `expr` in der Property `label`.

    Gueltige Werte fuer `type`: "Person", "Place", "Thing", "Event", "LegalAct".
    """
    term = expr.strip()
    if not term:
        raise ValueError("expr must not be empty")

    normalized_type: str | None = None
    if type is not None and type.strip():
        key = type.strip().lower().replace("-", "_").replace(" ", "_")
        normalized_type = ENTITY_TYPES.get(key)
        if normalized_type is None:
            valid = ", ".join(["Person", "Place", "Thing", "Event", "LegalAct"])
            raise ValueError(f"Unknown entity type {type!r}. Valid types: {valid}")

    safe_limit = max(1, min(limit, 100))

    cypher = """
    MATCH (e:Entity)
    WHERE toLower(e.label) CONTAINS toLower($expr)
      AND ($type IS NULL OR $type IN labels(e))
    RETURN e.uuid AS uuid,
           e.label AS label,
           [l IN labels(e) WHERE l <> 'Entity'] AS types
    ORDER BY size(e.label), e.label
    LIMIT $limit
    """

    rows = await _run_cypher(
        cypher,
        {
            "expr": term,
            "type": normalized_type,
            "limit": safe_limit,
        },
    )
    for row in rows:
        if not row.get("types"):
            row["types"] = ["Entity"]
    return rows


@mcp.tool
async def find_regesta(
    expr: str,
    year: int | str | None = None,
    place: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Findet Regesten mit dem Begriff `expr` in den Content-Knoten `Title`, `Summary` oder `Identifier`.

    Optional filterbar nach Jahr `year` (Content-Knoten `Date`) und Ausstellungsort `place`
    (Content-Knoten `PlaceOfIssue`).
    """
    term = expr.strip()
    if not term:
        raise ValueError("expr must not be empty")

    year_str = str(year).strip() if year is not None and str(year).strip() else None
    place_str = place.strip() if place is not None and place.strip() else None
    safe_limit = max(1, min(limit, 100))

    cypher = """
    MATCH (c:Content)-[:PART_OF]->(r:Regesta)
    WHERE (c:Title OR c:Summary OR c:Identifier)
      AND toLower(c.text) CONTAINS toLower($expr)
    WITH DISTINCT r
    WHERE ($year IS NULL OR EXISTS {
        MATCH (r)
        WHERE r.isoStartDate.year <= 1462 AND r.isoEndDate.year >= 1462
    })
      AND ($place IS NULL OR EXISTS {
        MATCH (p:Content:PlaceOfIssue)-[:PART_OF]->(r)
        WHERE toLower(p.text) CONTAINS toLower($place)
    })
    WITH r LIMIT $limit
    RETURN r.uuid AS uuid,
           r.regid AS regid,
           coalesce([(i:Content:Identifier)-[:PART_OF]->(r) | i.text][0], r.identifier) AS identifier,
           [(t:Content:Title)-[:PART_OF]->(r) | t.text][0] AS title,
           coalesce([(d:Content:Date)-[:PART_OF]->(r) | d.text][0], r.date) AS date,
           coalesce([(p:Content:PlaceOfIssue)-[:PART_OF]->(r) | p.text][0], r.placeOfIssue) AS place_of_issue,
           [(s:Content:Summary)-[:PART_OF]->(r) | s.text][0] AS summary
    """

    return await _run_cypher(
        cypher,
        {
            "expr": term,
            "year": year_str,
            "place": place_str,
            "limit": safe_limit,
        },
    )


@mcp.tool
async def get_entity_details(uuid: str) -> dict[str, Any] | None:
    """Gibt Details zu einer Entitaet (`uuid` aus `find_entities`) zurueck.

    Enthaelt Label, Typen, Metadaten-Annotationen (z. B. `wikidataId`, `origLabel`, `latLong`),
    ueber- und untergeordnete Entitaeten (`ri:isSubOf`) sowie die Anzahl verknuepfter Regesten.
    """
    entity_uuid = uuid.strip()
    if not entity_uuid:
        raise ValueError("uuid must not be empty")

    cypher = """
    MATCH (e:Entity {uuid: $uuid})
    OPTIONAL MATCH (e)-[:HAS_ANNOTATION]->(:Annotation {type: 'ri:appearsIn'})-[:REFERS_TO]->(r1:Regesta)
    WITH e, collect(DISTINCT r1.uuid) AS appears_ids
    OPTIONAL MATCH (r2:Regesta)-[:HAS_ANNOTATION]->(:Annotation)-[:REFERS_TO]->(e)
    WITH e, appears_ids, collect(DISTINCT r2.uuid) AS ref_ids
    WITH e, size(appears_ids + [x IN ref_ids WHERE NOT x IN appears_ids]) AS regesta_count
    RETURN e.uuid AS uuid,
           e.label AS label,
           [l IN labels(e) WHERE l <> 'Entity'] AS types,
           regesta_count,
           [
               (e)-[:HAS_ANNOTATION]->(a:Annotation)
               WHERE NOT (a)-[:REFERS_TO]->()
                 AND a.type IN ['wikidataId', 'origLabel', 'normalizedGerman', 'id', 'latLong', 'latitude', 'longitude']
               | {type: a.type, value: a.value}
           ] AS metadata,
           [
               (e)-[:HAS_ANNOTATION]->(:Annotation {type: 'ri:isSubOf'})-[:REFERS_TO]->(p:Entity)
               | {uuid: p.uuid, label: p.label}
           ] AS parents,
           [
               (ch:Entity)-[:HAS_ANNOTATION]->(:Annotation {type: 'ri:isSubOf'})-[:REFERS_TO]->(e)
               | {uuid: ch.uuid, label: ch.label}
           ][0..30] AS children
    """

    rows = await _run_cypher(cypher, {"uuid": entity_uuid})
    if not rows:
        return None

    row = rows[0]
    if not row.get("types"):
        row["types"] = ["Entity"]

    metadata_dict: dict[str, Any] = {}
    for item in row.get("metadata") or []:
        key = item.get("type")
        val = item.get("value")
        if key and val is not None:
            metadata_dict[key] = val
    row["metadata"] = metadata_dict
    return row


@mcp.tool
async def get_regesta_for_entity(
    entity_uuid: str,
    year_from: int | str | None = None,
    year_to: int | str | None = None,
    expr: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Findet alle Regesten, die mit einer Entitaet (`entity_uuid`) verknuepft sind.

    Folgt sowohl `ri:appearsIn` (Erwaehnungen von Personen/Orten/Sachen/Ereignissen)
    als auch `ri:placeOfIssue` und `ri:legalAct`. Optional filterbar nach Zeitraum
    (`year_from`, `year_to` ueber `isoStartDate`/`isoEndDate`) und Stichwort `expr`.
    """
    uid = entity_uuid.strip()
    if not uid:
        raise ValueError("entity_uuid must not be empty")

    parsed_year_from = int(str(year_from).strip()) if year_from is not None and str(year_from).strip() else None
    parsed_year_to = int(str(year_to).strip()) if year_to is not None and str(year_to).strip() else None
    term = expr.strip() if expr is not None and expr.strip() else None
    safe_limit = max(1, min(limit, 100))

    cypher = """
    MATCH (e:Entity {uuid: $uuid})
    CALL (e) {
        MATCH (e)-[:HAS_ANNOTATION]->(a:Annotation {type: 'ri:appearsIn'})-[:REFERS_TO]->(r:Regesta)
        RETURN r, a.type AS relation_type
        UNION
        MATCH (r:Regesta)-[:HAS_ANNOTATION]->(a:Annotation)-[:REFERS_TO]->(e)
        RETURN r, a.type AS relation_type
    }
    WITH r, collect(DISTINCT relation_type) AS relation_types
    WHERE ($year_from IS NULL OR r.isoEndDate.year >= $year_from)
      AND ($year_to IS NULL OR r.isoStartDate.year <= $year_to)
      AND ($expr IS NULL OR EXISTS {
          MATCH (c:Content)-[:PART_OF]->(r)
          WHERE (c:Title OR c:Summary OR c:Identifier OR c:Commentary OR c:Footnotes)
            AND toLower(c.text) CONTAINS toLower($expr)
      })
    WITH r, relation_types
    ORDER BY r.isoStartDate, r.identifier
    LIMIT $limit
    RETURN r.uuid AS uuid,
           r.regid AS regid,
           coalesce([(i:Content:Identifier)-[:PART_OF]->(r) | i.text][0], r.identifier) AS identifier,
           [(t:Content:Title)-[:PART_OF]->(r) | t.text][0] AS title,
           coalesce([(d:Content:Date)-[:PART_OF]->(r) | d.text][0], r.date) AS date,
           coalesce([(p:Content:PlaceOfIssue)-[:PART_OF]->(r) | p.text][0], r.placeOfIssue) AS place_of_issue,
           [(s:Content:Summary)-[:PART_OF]->(r) | s.text][0] AS summary,
           relation_types
    """

    return await _run_cypher(
        cypher,
        {
            "uuid": uid,
            "year_from": parsed_year_from,
            "year_to": parsed_year_to,
            "expr": term,
            "limit": safe_limit,
        },
    )


@mcp.tool
async def get_regesta_details(identifier_or_uuid: str) -> dict[str, Any] | None:
    """Gibt alle vollstaendigen Details zu einem einzelnen Regest zurueck.

    Akzeptiert `uuid`, `identifier` (z. B. "Chmel n. 2775") oder `regid`.
    Liefert saemtliche Content-Knoten (`Title`, `Summary`, `Date`, `PlaceOfIssue`, `Commentary`,
    `Footnotes`, `ArchivalHistory`, `Witnesses`, ...) sowie alle verknuepften Entitaeten und Rechtsakte.
    """
    key = identifier_or_uuid.strip()
    if not key:
        raise ValueError("identifier_or_uuid must not be empty")

    cypher = """
    MATCH (r:Regesta)
    WHERE r.uuid = $key OR r.identifier = $key OR r.regid = $key
    WITH r LIMIT 1
    RETURN r.uuid AS uuid,
           r.regid AS regid,
           r.identifier AS identifier,
           r.date AS date,
           toString(r.isoStartDate) AS iso_start_date,
           toString(r.isoEndDate) AS iso_end_date,
           r.placeOfIssue AS place_of_issue,
           r.department AS department,
           r.url AS url,
           [
               (c:Content)-[:PART_OF]->(r)
               | {
                   type: coalesce(c.label, [l IN labels(c) WHERE NOT l IN ['Content', 'Text']][0]),
                   text: c.text
               }
           ] AS contents,
           [
               (e:Entity)-[:HAS_ANNOTATION]->(a:Annotation {type: 'ri:appearsIn'})-[:REFERS_TO]->(r)
               | {
                   uuid: e.uuid,
                   label: e.label,
                   types: [l IN labels(e) WHERE l <> 'Entity'],
                   relation: a.type
               }
           ] AS mentioned_entities,
           [
               (r)-[:HAS_ANNOTATION]->(a:Annotation)-[:REFERS_TO]->(e:Entity)
               | {
                   uuid: e.uuid,
                   label: e.label,
                   types: [l IN labels(e) WHERE l <> 'Entity'],
                   relation: a.type,
                   verb: a.verb,
                   original: a.original
               }
           ] AS annotations
    """

    rows = await _run_cypher(cypher, {"key": key})
    if not rows:
        return None

    row = rows[0]
    for ent in row.get("mentioned_entities") or []:
        if not ent.get("types"):
            ent["types"] = ["Entity"]

    cleaned_annotations: list[dict[str, Any]] = []
    for ann in row.get("annotations") or []:
        if not ann.get("types"):
            ann["types"] = ["Entity"]
        cleaned_annotations.append({k: v for k, v in ann.items() if v is not None})
    row["annotations"] = cleaned_annotations

    return row


if __name__ == "__main__":
    mcp.run(transport="http", host="127.0.0.1", port=8081)
