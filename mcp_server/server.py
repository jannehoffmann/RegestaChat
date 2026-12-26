import logging
import os
import re
from typing import Literal, Optional

import httpx
from dotenv import find_dotenv, load_dotenv
from fastmcp import FastMCP

load_dotenv(find_dotenv())

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

NEO4J_HTTP_URL = os.getenv("NEO4J_HTTP_URL", "http://localhost:7474").rstrip("/")
NEO4J_USER     = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "password")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")
PAGE_SIZE      = 10

mcp = FastMCP("Regesta Imperii")


def run_query(cypher: str, params: dict) -> list[dict]:
    url = f"{NEO4J_HTTP_URL}/db/{NEO4J_DATABASE}/tx/commit"
    payload = {
        "statements": [
            {
                "statement": cypher,
                "parameters": params or {},
            }
        ]
    }
    auth = httpx.BasicAuth(NEO4J_USER, NEO4J_PASSWORD) if NEO4J_USER else None

    with httpx.Client(timeout=30.0) as client:
        response = client.post(url, json=payload, auth=auth)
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


# ──────────────────────────────────────────────────────────────────────────────
# Hilfsfunktionen: Datum & Volltext
# ──────────────────────────────────────────────────────────────────────────────
_DATE_RE = re.compile(r"^\s*(\d{1,4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?\s*$")


def norm_date(value: str, end: bool = False) -> str:
    """
    Normalisiert 'YYYY', 'YYYY-MM' oder 'YYYY-MM-DD' auf das Format der Normdaten
    (r.startDate / r.endDate, z.B. '0840-10-01'). Fehlende Teile werden als Anfang
    bzw. Ende des Zeitraums ergänzt. Wirft ValueError bei ungültiger Eingabe.
    """
    m = _DATE_RE.match(value or "")
    if not m:
        raise ValueError(f"Ungültiges Datum '{value}', erwartet YYYY, YYYY-MM oder YYYY-MM-DD.")
    year, month, day = m.groups()
    month = month or ("12" if end else "01")
    day = day or ("31" if end else "01")  # reiner String-Vergleich, '31' ist als Obergrenze immer gültig
    return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"


def add_date_filters(filters: list[str], params: dict, date_from: Optional[str], date_to: Optional[str]) -> None:
    """Ein Regest passt, wenn sein Zeitraum (startDate–endDate) den gesuchten Zeitraum überschneidet."""
    if date_from:
        filters.append("r.endDate >= $date_from")
        params["date_from"] = norm_date(date_from)
    if date_to:
        filters.append("r.startDate <= $date_to")
        params["date_to"] = norm_date(date_to, end=True)


def to_lucene(text: str, fuzzy: bool) -> str:
    """
    Baut aus Freitext eine Lucene-Abfrage für die Volltextindizes. Alle Wörter müssen vorkommen.
    Ohne fuzzy: Wortanfang (nurnberg*), mit fuzzy zusätzlich ähnliche Schreibweisen (nurnberg~).
    """
    terms = [t.lower() for t in re.findall(r"\w+", text or "")]
    parts = []
    for t in terms:
        if fuzzy and len(t) >= 4:
            edits = 1 if len(t) <= 5 else 2
            parts.append(f"({t}~{edits} OR {t}*)")
        else:
            parts.append(f"{t}*" if len(t) >= 3 else t)
    return " AND ".join(parts)


_YEAR_RE = re.compile(r"\d{3,4}")


def date_line(reg: dict) -> str:
    """Kopfzeilen-Datum; Normdaten nur als Hilfsangabe, wenn das Kopfzeilen-Datum keine Jahreszahl enthält."""
    head = (reg.get("date") or "").strip()
    if head and _YEAR_RE.search(head):
        return f"Datum (Kopfzeile): {head}"
    start, end = reg.get("startDate"), reg.get("endDate")
    if start and end and start != end:
        norm = f"{start} bis {end}"
    else:
        norm = start or end or "–"
    return f"Datum (Kopfzeile): {head or 'o.D.'}  |  Normdaten (Hilfsangabe): {norm}"


def fmt_regesta_list(rows: list[dict], page: int, total_hint: str = "") -> str:
    if not rows:
        return "Keine Regesten gefunden."
    lines = [f"Seite {page} · {len(rows)} Ergebnisse{' ' + total_hint if total_hint else ''}"]
    for row in rows:
        reg          = row.get("r", row)
        summary_text = row.get("summary") or ""
        identifier   = reg.get("identifier") or reg.get("regestaNumber") or "–"
        kopfzeile    = reg.get("label") or identifier
        snippet      = summary_text[:200]
        uid          = reg.get("uid") or reg.get("uuid") or ""
        url          = reg.get("url") or ""

        head = f"▸ Identifier: {identifier} | {date_line(reg)}"
        if kopfzeile and kopfzeile != identifier:
            head += f" | Kopfzeile: {kopfzeile}"

        entry_lines = [head]
        if snippet:
            entry_lines.append(f"  {snippet}{'…' if len(summary_text) > 200 else ''}")
        meta_parts = []
        if identifier == "–" and uid:
            meta_parts.append(f"Lookup-UID: {uid}")
        if url:
            meta_parts.append(f"URL: {url}")
        if meta_parts:
            entry_lines.append(f"  {'  '.join(meta_parts)}")
        lines.append("\n".join(entry_lines))
    return "\n".join(lines)


# ──────────────────────────────────────────────────────────────────────────────
# TOOL 1 – Volltext-, Datums- und Aussteller-Suche
# ──────────────────────────────────────────────────────────────────────────────
@mcp.tool()
def search_regesta(
    query: Optional[str] = None,
    issuer_name: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    fuzzy: bool = False,
    sort: Literal["date", "relevance"] = "date",
    page: int = 1,
) -> str:
    """
    Durchsucht Regesten nach Text, Aussteller (z.B. 'Friedrich III.') oder Zeitraum.
    Die Textsuche nutzt einen Volltextindex über Regest-Text und Kommentar: alle Wörter müssen
    vorkommen, Wortanfänge genügen ('Nürnberg' findet auch 'Nürnberger').
    Liefert die exakte Suche nichts, wird automatisch unscharf (fuzzy) gesucht.

    :param query: Suchbegriffe im Regest-Text oder Kommentar (einzelne Wörter, keine ganzen Sätze).
    :param issuer_name: Name des Ausstellers / Herrschers (filtert auf die Kopfzeile).
    :param date_from: Beginn des Zeitraums: YYYY, YYYY-MM oder YYYY-MM-DD.
    :param date_to: Ende des Zeitraums: YYYY, YYYY-MM oder YYYY-MM-DD.
    :param fuzzy: Unscharfe Suche, findet auch abweichende Schreibweisen (z.B. 'Nurenberg' -> 'Nürnberg').
    :param sort: 'date' (chronologisch, Standard) oder 'relevance' (beste Treffer zuerst).
    :param page: Seitennummer (Standard: 1).
    """
    if not query and not issuer_name and not date_from and not date_to:
        return "Bitte mindestens ein Suchkriterium (query, issuer_name, date_from/to) angeben."

    skip = (page - 1) * PAGE_SIZE
    params: dict = {"skip": skip, "limit": PAGE_SIZE}

    filters = []
    if issuer_name:
        filters.append("toLower(r.label) CONTAINS toLower($issuer_name)")
        params["issuer_name"] = issuer_name
    try:
        add_date_filters(filters, params, date_from, date_to)
    except ValueError as e:
        return str(e)
    where = ("WHERE " + " AND ".join(filters)) if filters else ""

    def build(lucene: Optional[str]) -> tuple[str, str]:
        if lucene:
            match = f"""
                CALL () {{
                    CALL db.index.fulltext.queryNodes('summary_search', $lucene) YIELD node, score RETURN node, score
                    UNION ALL
                    CALL db.index.fulltext.queryNodes('commentary_search', $lucene) YIELD node, score RETURN node, score
                }}
                MATCH (node)-[:PART_OF]->(r:Regesta)
                {where}
                WITH r, max(score) AS score
            """
        else:
            match = f"""
                MATCH (r:Regesta)
                {where}
                WITH r, 0 AS score
            """
        order = "score DESC, r.startDate ASC" if sort == "relevance" and lucene else "r.startDate ASC"
        count_cypher = f"{match} RETURN count(r) AS total"
        cypher = f"""
            {match}
            ORDER BY {order}
            SKIP $skip LIMIT $limit
            OPTIONAL MATCH (s:Summary)-[:PART_OF]->(r)
            RETURN r, s.text AS summary
        """
        return count_cypher, cypher

    try:
        note = ""
        lucene = to_lucene(query, fuzzy) if query else None
        if query and not lucene:
            return "Der Suchbegriff enthält keine verwertbaren Wörter."
        params["lucene"] = lucene

        count_cypher, cypher = build(lucene)
        total_results = run_query(count_cypher, params)[0]["total"]

        # Automatischer Fallback auf unscharfe Suche
        if total_results == 0 and query and not fuzzy:
            params["lucene"] = to_lucene(query, True)
            count_cypher, cypher = build(params["lucene"])
            total_results = run_query(count_cypher, params)[0]["total"]
            if total_results:
                note = "Hinweis: Exakte Suche ohne Treffer, Ergebnisse stammen aus der unscharfen Suche (fuzzy).\n"

        if total_results == 0:
            return ("Keine Regesten gefunden. Versuche andere Schreibweisen, Synonyme, "
                    "einzelne Stichwörter, weniger Filter oder find_register_entry.")

        total_pages = (total_results + PAGE_SIZE - 1) // PAGE_SIZE
        hint = f"(insgesamt {total_results} Treffer auf {total_pages} Seiten)"
        return note + fmt_regesta_list(run_query(cypher, params), page, total_hint=hint)
    except Exception as e:
        logger.error(e)
        return f"Datenbankfehler: {e}"


# ──────────────────────────────────────────────────────────────────────────────
# TOOL 2 – Registerbaum erkunden (Entity Navigation)
# ──────────────────────────────────────────────────────────────────────────────
@mcp.tool()
def find_register_entry(name: str) -> str:
    """
    Sucht nach Registereinträgen (Personen, Orte, Dinge) und zeigt deren Typen sowie die
    Anzahl vorhandener Unterkategorien.
    Die Suche ist unscharf und findet auch abweichende (historische) Schreibweisen,
    z.B. 'Nürnberg' -> 'Nurenberg', 'Nuremberg', 'Nurinberg'.
    Nutze dies VOR search_register oder get_entity_details, um die exakten Namen zu finden. Prüfe dabei ALLE
    relevanten Schreibweisen, da Regesten oft nur unter einer Variante verknüpft sind.

    :param name: Der gesuchte Name oder Teilstring (z.B. 'Nürnberg', 'Friedrich').
    """
    lucene = to_lucene(name, fuzzy=True)
    if not lucene:
        return "Der Suchbegriff enthält keine verwertbaren Wörter."
    cypher = """
        CALL db.index.fulltext.queryNodes('entity_search', $lucene) YIELD node AS e, score
        WITH e, score
        ORDER BY
            CASE
                WHEN toLower(e.label) = toLower($name) THEN 0
                WHEN toLower(e.label) STARTS WITH toLower($name) THEN 1
                ELSE 2
            END ASC,
            score DESC,
            size(e.label) ASC
        LIMIT 30
        RETURN e.label AS label,
               [l IN labels(e) WHERE l <> 'Entity'] AS types,
               e.numberOfChilds AS children
    """
    try:
        rows = run_query(cypher, {"name": name, "lucene": lucene})
        if not rows:
            return "Keine entsprechenden Registereinträge gefunden. Versuche eine andere Schreibweise oder einen Teilbegriff."

        lines = ["Gefundene Registereinträge inkl. ähnlicher Schreibweisen (für search_register nutzen):"]
        for r in rows:
            types = f" [{', '.join(r['types'])}]" if r.get("types") else ""
            lines.append(f"▸ {r['label']}{types} (Unterkategorien: {r.get('children') or 0})")
        return "\n".join(lines)
    except Exception as e:
        logger.error(e)
        return f"Datenbankfehler: {e}"


# ──────────────────────────────────────────────────────────────────────────────
# TOOL 3 – Register-Suche mit optionalem Aussteller-Filter
# ──────────────────────────────────────────────────────────────────────────────
@mcp.tool()
def search_register(
    entity_name: str,
    exact: bool = False,
    issuer_name: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
) -> str:
    """
    Findet Regesten, in denen eine Person/Ort/Sache als Entität erwähnt wird oder die an einem
    Ort ausgestellt wurden. Erlaubt Kombination mit Aussteller (z.B. "Wie stand Friedrich III. zu Nürnberg?").
    Standardmäßig genügt ein Teilstring des Registerlabels. Da Registerlabels oft lang und beschreibend
    sind, trifft das auch fremde Einträge (z.B. 'Canossa' -> 'Mathilde von Tuszien-Canossa, ...').
    Mit exact=true wird nur der Eintrag mit genau diesem Label durchsucht.

    :param entity_name: Der Entitätsname, idealerweise das vollständige Label aus find_register_entry (z.B. 'Nürnberg').
    :param exact: Nur Registereinträge mit exakt diesem Label (Groß-/Kleinschreibung egal) statt Teilstring-Suche.
                  Empfohlen, wenn entity_name ein vollständiges Label aus find_register_entry ist.
    :param issuer_name: Optionaler Name des Ausstellers zur Kombination (z.B. 'Friedrich III.').
    :param date_from: Optionaler Beginn des Zeitraums: YYYY, YYYY-MM oder YYYY-MM-DD.
    :param date_to: Optionales Ende des Zeitraums: YYYY, YYYY-MM oder YYYY-MM-DD.
    :param page: Seitennummer (Standard: 1).
    """
    skip = (page - 1) * PAGE_SIZE
    params: dict = {"name": entity_name, "skip": skip, "limit": PAGE_SIZE}

    entity_filter = ("toLower(e.label) = toLower($name)" if exact
                     else "toLower(e.label) CONTAINS toLower($name)")

    filters = []
    if issuer_name:
        filters.append("toLower(r.label) CONTAINS toLower($issuer_name)")
        params["issuer_name"] = issuer_name
    try:
        add_date_filters(filters, params, date_from, date_to)
    except ValueError as e:
        return str(e)

    where = ("WHERE " + " AND ".join(filters)) if filters else ""
    # Die beiden Verknüpfungsarten laufen in entgegengesetzte Richtungen:
    #   Registernachweise: (Entity)-[:HAS_ANNOTATION]->(Annotation {ri:appearsIn})-[:REFERS_TO]->(Regesta)
    #   Ausstellungsorte:  (Regesta)-[:HAS_ANNOTATION]->(Annotation {ri:placeOfIssue})-[:REFERS_TO]->(Entity)
    match = f"""
        MATCH (e:Entity)
        WHERE {entity_filter}
        CALL (e) {{
            MATCH (e)-[:HAS_ANNOTATION]->(:Annotation {{type: 'ri:appearsIn'}})-[:REFERS_TO]->(r:Regesta)
            RETURN r
            UNION
            MATCH (r:Regesta)-[:HAS_ANNOTATION]->(:Annotation {{type: 'ri:placeOfIssue'}})-[:REFERS_TO]->(e)
            RETURN r
        }}
        WITH r, e
        {where}
    """

    try:
        total_results = run_query(f"{match} RETURN count(DISTINCT r) AS total", params)[0]["total"]
    except Exception as e:
        logger.error(f"Count-Fehler: {e}")
        return f"Datenbankfehler beim Zählen: {e}"

    if total_results == 0:
        return ("Keine Regesten zu diesem Registereintrag gefunden. Prüfe mit find_register_entry "
                "andere Schreibweisen oder nutze search_regesta mit fuzzy=true.")

    total_pages = (total_results + PAGE_SIZE - 1) // PAGE_SIZE
    hint = f"(insgesamt {total_results} Treffer auf {total_pages} Seiten)"

    cypher = f"""
        {match}
        WITH r, collect(DISTINCT e.label)[0] AS registerLabel
        ORDER BY r.startDate ASC
        SKIP $skip LIMIT $limit
        OPTIONAL MATCH (s:Summary)-[:PART_OF]->(r)
        RETURN r, s.text AS summary, registerLabel
    """
    try:
        rows = run_query(cypher, params)
        if not rows:
            return "Keine Regesten auf dieser Seite."
        header = f"Register-Treffer für: '{rows[0].get('registerLabel', entity_name)}'\n"
        return header + fmt_regesta_list(rows, page, total_hint=hint)
    except Exception as e:
        logger.error(e)
        return f"Datenbankfehler: {e}"


# ──────────────────────────────────────────────────────────────────────────────
# TOOL 4 – Regest-Detail
# ──────────────────────────────────────────────────────────────────────────────
# Reihenfolge und Beschriftung der Textteile (Labels der Text-Knoten mit PART_OF)
DETAIL_SECTIONS = [
    ("Summary", "Regest (Zusammenfassung)"),
    ("Text", "Volltext"),
    ("OriginalDate", "Originaldatierung (Quellenwortlaut)"),
    ("Recipient", "Empfänger"),
    ("Commentary", "Kommentar"),
    ("ArchivalHistory", "Überlieferung"),
    ("Witnesses", "Zeugen"),
    ("Clerk", "Schreiber"),
    ("Chancellor", "Kanzler"),
    ("Incipit", "Incipit"),
    ("VersoNote", "Rückvermerk"),
    ("Annotations", "Anmerkungen"),
    ("Literature", "Literatur"),
    ("Footnotes", "Fußnoten"),
]
# Bibliographisch-archivalischer Apparat: standardmäßig ausgeblendet, über include_apparatus=True abrufbar
APPARATUS_SECTIONS = {"ArchivalHistory", "Witnesses", "Literature"}
# Diese Teile stecken bereits in der Kopfzeile
HEADER_PARTS = {"Title", "Date", "PlaceOfIssue", "Identifier"}


@mcp.tool()
def get_regesta_detail(identifier_or_uid: str, include_apparatus: bool = False) -> str:
    """
    Lädt die inhaltlichen Details eines einzelnen Regests (Kopfzeile, Normdaten,
    Regest-Zusammenfassung, Originaldatierung, Empfänger, Kommentar, Schreiber, Kanzler,
    Incipit, Rückvermerk, Anmerkungen und Fußnoten).
    Überlieferung, Zeugen und Literatur werden standardmäßig ausgeblendet, um Kontext zu
    sparen; sind sie beim Regest vorhanden, weist ein Hinweis am Ende darauf hin.

    :param identifier_or_uid: Der zitierfähige Identifier (z.B. 'RI XIII H. 27 n. 107') oder die interne Lookup-UID.
    :param include_apparatus: Wenn True, werden zusätzlich Überlieferung, Zeugen und Literatur ausgegeben (Standard: False).
    """
    cypher = """
        MATCH (r:Regesta)
        WHERE r.identifier = $id OR r.uid = $id
        WITH r LIMIT 1
        OPTIONAL MATCH (t:Text)-[:PART_OF]->(r)
        RETURN r, collect({labels: labels(t), text: t.text, html: t.htmlText}) AS parts
    """
    try:
        rows = run_query(cypher, {"id": identifier_or_uid})
        if not rows:
            return f"Kein Regest gefunden für '{identifier_or_uid}'."
        r, parts = rows[0]["r"], rows[0]["parts"]

        texts: dict[str, str] = {}
        for p in parts:
            labels = [l for l in (p.get("labels") or []) if l not in ("Content", "Text")]
            # Volltext-Knoten tragen nur die Labels Content/Text
            key = labels[0] if labels else "Text"
            val = p.get("text") or p.get("html")
            if val and key not in texts:
                texts[key] = val

        def section(label: str, val) -> str:
            if not val:
                return ""
            return f"\n{'─' * 60}\n**{label}**\n{val}\n"

        identifier = r.get("identifier") or r.get("regestaNumber") or identifier_or_uid
        out = [
            f"# {identifier}",
            f"**Kopfzeile:** {r.get('label') or '–'}",
            f"**Aussteller:** {texts.get('Title') or '–'}",
            f"**Datum (Kopfzeile, maßgeblich):** {texts.get('Date') or r.get('date') or 'unbekannt'}",
            f"**Ausstellungsort (Kopfzeile):** {texts.get('PlaceOfIssue') or r.get('placeOfIssue') or '–'}",
            f"**Normdaten (nur Hilfsangabe):** {r.get('startDate') or '–'} bis {r.get('endDate') or '–'}",
            f"**Abteilung:** {r.get('department') or '–'}",
            f"**URL:** {r.get('url') or '–'}",
        ]
        fallbacks = {
            "Commentary": r.get("commentary"),
            "ArchivalHistory": r.get("archivalHistory"),
            "Witnesses": r.get("witnesses"),
            "Incipit": r.get("incipit"),
            "Literature": r.get("literature"),
            "Footnotes": r.get("footnotes"),
        }
        omitted_labels: list[str] = []
        for key, label in DETAIL_SECTIONS:
            val = texts.get(key) or fallbacks.get(key)
            if key in APPARATUS_SECTIONS and not include_apparatus:
                if val:
                    omitted_labels.append(label)
                continue
            out.append(section(label, val))
        # Unbekannte Textteile nicht verschlucken
        known_sections = {k for k, _ in DETAIL_SECTIONS}
        for key, val in texts.items():
            if key not in HEADER_PARTS and key not in known_sections:
                out.append(section(key, val))
        if omitted_labels:
            out.append(
                f"\nHinweis: Weitere Abschnitte verfügbar (mit include_apparatus=true abrufbar): {', '.join(omitted_labels)}"
            )
        return "\n".join(filter(None, out))
    except Exception as e:
        logger.error(e)
        return f"Datenbankfehler: {e}"


# ──────────────────────────────────────────────────────────────────────────────
# TOOL 5 – Entitäts-Details (Metadaten & Register-Hierarchie)
# ──────────────────────────────────────────────────────────────────────────────
METADATA_LABELS = [
    ("wikidataId", "Wikidata-ID"),
    ("origLabel", "Originallabel"),
    ("normalizedGerman", "Normalisiert (DE)"),
    ("id", "Register-ID"),
    ("latLong", "Koordinaten"),
    ("latitude", "Breitengrad"),
    ("longitude", "Längengrad"),
]


@mcp.tool()
def get_entity_details(entity_name_or_uuid: str) -> str:
    """
    Lädt Details zu einem einzelnen Registereintrag (Typen, Anzahl verknüpfter Regesten,
    Metadaten wie Wikidata-ID oder Koordinaten sowie über- und untergeordnete Einträge im
    Registerbaum über `ri:isSubOf`).
    Nutze dies nach `find_register_entry`, um Unterkategorien (z.B. 'Familie', 'Hof') oder
    Metadaten eines Eintrags zu erkunden.

    :param entity_name_or_uuid: Das vollständige Label aus `find_register_entry` oder die UUID der Entität.
    """
    key = (entity_name_or_uuid or "").strip()
    if not key:
        return "Bitte ein Entitäts-Label oder eine UUID angeben."

    cypher = """
        MATCH (e:Entity)
        WHERE e.uuid = $key OR toLower(e.label) = toLower($key)
        WITH e
        ORDER BY coalesce(e.numberOfChilds, 0) DESC
        LIMIT 1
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
                   | {uuid: p.uuid, label: p.label, types: [l IN labels(p) WHERE l <> 'Entity']}
               ] AS parents,
               [
                   (ch:Entity)-[:HAS_ANNOTATION]->(:Annotation {type: 'ri:isSubOf'})-[:REFERS_TO]->(e)
                   | {uuid: ch.uuid, label: ch.label, types: [l IN labels(ch) WHERE l <> 'Entity'], children: coalesce(ch.numberOfChilds, 0)}
               ][0..30] AS children
    """
    try:
        rows = run_query(cypher, {"key": key})
        if not rows:
            return (
                f"Kein Registereintrag gefunden für '{entity_name_or_uuid}'. "
                "Nutze `find_register_entry`, um das exakte Label zu ermitteln."
            )

        row = rows[0]
        types = row.get("types") or ["Entity"]
        out = [
            f"# {row.get('label') or key}",
            f"**Typen:** {', '.join(types)}",
            f"**UUID:** {row.get('uuid') or '–'}",
            f"**Verknüpfte Regesten:** {row.get('regesta_count') or 0}",
        ]

        meta_map: dict[str, str] = {}
        for item in row.get("metadata") or []:
            m_key, m_val = item.get("type"), item.get("value")
            if m_key and m_val is not None and m_key not in meta_map:
                meta_map[m_key] = str(m_val)

        for m_key, m_label in METADATA_LABELS:
            if m_key in meta_map:
                if m_key in ("latitude", "longitude") and "latLong" in meta_map:
                    continue
                out.append(f"**{m_label}:** {meta_map[m_key]}")

        parents = row.get("parents") or []
        if parents:
            out.append(f"\n{'─' * 60}\n**Übergeordnete Einträge**")
            for p in parents:
                p_types = f" [{', '.join(p['types'])}]" if p.get("types") else ""
                out.append(f"▸ {p['label']}{p_types}")

        children = row.get("children") or []
        if children:
            out.append(f"\n{'─' * 60}\n**Unterkategorien ({len(children)} Einträge)**")
            for ch in children:
                ch_types = f" [{', '.join(ch['types'])}]" if ch.get("types") else ""
                sub_cnt = ch.get("children") or 0
                suffix = f" (Unterkategorien: {sub_cnt})" if sub_cnt else ""
                out.append(f"▸ {ch['label']}{ch_types}{suffix}")

        return "\n".join(out)
    except Exception as e:
        logger.error(e)
        return f"Datenbankfehler: {e}"


def main():
    logger.info(f"Starting Regesta Imperii MCP server on {NEO4J_HTTP_URL}")
    mcp.run(transport="http", host="0.0.0.0", port=8081)


if __name__ == "__main__":
    main()
