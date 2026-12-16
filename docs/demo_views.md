# Demo views — clean graph pictures for the presentation

Paste these into Neo4j (console.neo4j.io → your instance → **Query**).
Each one shows only the few bubbles that tell one story.

**Before the demo:**
- Set captions: click a label chip (e.g. `Product`) → Caption → `name`. For `Review`, choose `rating`.
- Turn **off** "Connect result nodes" in settings (avoids extra arrows).
- Never run `MATCH (n) RETURN n` (it draws everything: a hairball).

> Line for the demo: *"The graph holds the whole company, but each question
> lights up only the connections that matter."*

---

## 0. The map: our ontology (12 bubbles)
```cypher
CALL db.schema.visualization()
```

## 1. Story 1 — Oat Milk at risk in the East store
```cypher
MATCH (st:Store {storeId:"S04"})-[k:STOCKS]->(p:Product {name:"Oat Milk"})-[:SUPPLIED_BY]->(s:Supplier)
MATCH (alt:Product)-[:SUBSTITUTE_FOR]->(p)
MATCH (alt)-[:SUPPLIED_BY]->(s2:Supplier)
RETURN st, k, p, s, alt, s2
```
Why GreenFarm is the problem (its late shipments to that store):
```cypher
MATCH (sh:Shipment)-[:FROM]->(s:Supplier {name:"GreenFarm Co"}), (sh)-[:TO]->(st:Store {storeId:"S04"})
WHERE sh.delayDays > 0
RETURN sh, s, st
```

## 2. Story 2 — Why South revenue dropped
```cypher
MATCH (pr:Promotion {name:"Autumn Savings"})-[:RUNS_IN]->(r:Region),
      (pr)-[:APPLIES_TO]->(p:Product),
      (st:Store)-[:IN_REGION]->(r)
OPTIONAL MATCH (st)-[k:STOCKS]->(p) WHERE k.qty = 0
RETURN pr, r, p, st, k
```

## 3. Story 3 — Price complaints and a cheaper option
```cypher
MATCH (rv:Review)-[:ABOUT]->(p:Product {name:"Premium Almond Butter"})
WHERE rv.rating <= 2
MATCH (alt:Product)-[:SUBSTITUTE_FOR]->(p)
RETURN rv, p, alt
```

## 4. Supplier impact — who gets hurt if GreenFarm fails
Numbers are clearer as a table than as bubbles, so run:
`.venv/Scripts/python.exe src/demo_queries.py 2`

## 5. One customer's world (multi-hop in one picture)
```cypher
MATCH path = (:Segment)<-[:BELONGS_TO]-(c:Customer {customerId:"C0010"})-[:PLACED]->(:Order)-[:CONTAINS]->(:Product)
RETURN path
```
