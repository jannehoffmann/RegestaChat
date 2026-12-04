# Datenvorverarbeitung

**TSV-Datei in den `import`-Ordner der DB legen:** DBMS `…` → **Open Folder** → **Import**.

## 1) Identifier-Kollision auflösen

```cypher
MATCH (n:Regesta {regid:'1442-04-19_1_0_13_0_0_489a_489'})
SET n.identifier = 'Chmel n. 489a',
    n.label = replace(n.label, 'Chmel n. 489', 'Chmel n. 489a')
WITH n
MATCH (c:Content {label:'identifier'})-[:PART_OF]->(n)
SET c.text='Chmel n. 489a', c.origText='Chmel n. 489a', c.htmlText='Chmel n. 489a';

MATCH (n:Regesta {regid:'1441-02-02_1_0_13_0_0_218a_218'})
SET n.identifier = 'Chmel n. 218a',
    n.label = replace(n.label, 'Chmel n. 218', 'Chmel n. 218a')
WITH n
MATCH (c:Content {label:'identifier'})-[:PART_OF]->(n)
SET c.text='Chmel n. 218a', c.origText='Chmel n. 218a', c.htmlText='Chmel n. 218a';
```

## 2) Place-of-Issue-Fix


```cypher
MATCH (:Regesta)-[:HAS_ANNOTATION]->(:Annotation {type:'ri:placeOfIssue'})-[:REFERS_TO]->(pu:Place)
WITH DISTINCT pu.label AS lab WHERE lab IS NOT NULL AND lab <> ''
WITH collect(lab) AS places
MATCH (r:Regesta)-[:PART_OF]->(:Volume)-[:PART_OF]->(:Department {label:'RI13'})
WHERE NOT (r)-[:HAS_ANNOTATION]->(:Annotation {type:'ri:placeOfIssue'})
WITH r, places, coalesce(r.origPlaceOfIssue, r.placeOfIssue, '') AS orig
WITH r, orig, [x IN places WHERE orig CONTAINS x] AS hits
WITH r, orig, reduce(best = '', x IN hits | CASE WHEN size(x) > size(best) THEN x ELSE best END) AS found
WITH r, orig, CASE WHEN found = '' THEN '-' ELSE found END AS zielLabel
MATCH (target:Place {label: zielLabel})
WITH r, orig, zielLabel, head(collect(target)) AS target
SET r.placeOfIssue = target.label
CREATE (a:Annotation:RegestaAnnotation {
  uuid: randomUUID(), label:'placeOfIssue', original: orig,
  type:'ri:placeOfIssue', source:'placeOfIssueFix'
})
CREATE (r)-[:HAS_ANNOTATION]->(a)
CREATE (a)-[:REFERS_TO]->(target)
RETURN count(*) AS n
```

## 3) Rechtsakte importieren und erstellen

```cypher
LOAD CSV WITH HEADERS FROM 'file:///zuordnung_rechtsakt.tsv' AS row FIELDTERMINATOR '\t'
MERGE (e:Entity:LegalAct {label: row.kategorie})
  ON CREATE SET e.uuid = randomUUID(), e.source = 'LLM based LegalAct Extension'
WITH row, e
MATCH (reg:Regesta {identifier: row.identifier})
CREATE (ann:Annotation:RegestaAnnotation {
  uuid: randomUUID(), type:'ri:legalAct', label:'legalAct',
  role:'rechtsakt', verb: row.verb, source:'LLM based LegalAct Extension'
})
CREATE (reg)-[:HAS_ANNOTATION]->(ann)
CREATE (ann)-[:REFERS_TO]->(e)
RETURN count(*) AS n
```