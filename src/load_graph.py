"""
load_graph.py - STEP 3: load the CSV "source systems" into Neo4j.

Run:            .venv/Scripts/python.exe src/load_graph.py
Fresh start:    .venv/Scripts/python.exe src/load_graph.py --reset

THE BIG IDEA
    Tables connect things with FOREIGN KEYS (an ID column pointing at
    another table). A graph connects things with RELATIONSHIPS (real arrows).
    This script converts one into the other:

        orders.csv:  orderId=O00002, customerId=C0093
                                  |
                                  v
        graph:       (:Customer {customerId:'C0093'})-[:PLACED]->(:Order {orderId:'O00002'})

THREE TECHNIQUES YOU WILL SEE
    1. CONSTRAINTS - "every Product must have a unique sku". Neo4j then
       refuses duplicates AND builds an index, so lookups by sku are fast.
    2. MERGE (not CREATE) - MERGE means "find it, or create it if missing".
       So running this script twice does NOT create duplicates. A script you
       can safely re-run is called IDEMPOTENT. Real pipelines must be.
    3. UNWIND batching - instead of 2,874 separate network calls (one per
       order line), we send a LIST of rows in one call, and Cypher's
       UNWIND turns that list back into rows on the server. Much faster.
"""

import csv
import sys

from config import DATA_DIR, get_neo4j_driver

BATCH_SIZE = 1000


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

def read_csv(filename, numbers=(), integers=()):
    """
    Read a CSV into a list of dicts. CSV values are always TEXT, so we
    convert the numeric columns ourselves. Otherwise Neo4j would store
    "3.49" as a string, and math or comparisons on it would be wrong.
    """
    with open(DATA_DIR / filename, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for col in numbers:
            r[col] = float(r[col]) if r[col] != "" else None
        for col in integers:
            r[col] = int(r[col])
    return rows


def run_batched(driver, label, cypher, rows):
    """Send rows to Neo4j in chunks of BATCH_SIZE; each chunk = one call."""
    for start in range(0, len(rows), BATCH_SIZE):
        driver.execute_query(cypher, rows=rows[start:start + BATCH_SIZE])
    print(f"  loaded {label:<28} ({len(rows)} rows)")


# ----------------------------------------------------------------------
# 1. Constraints (run once; IF NOT EXISTS makes them safe to re-run)
# ----------------------------------------------------------------------

UNIQUE_KEYS = {  # label -> property that must be unique
    "Region": "name", "Store": "storeId", "Segment": "name",
    "Supplier": "supplierId", "Category": "name", "Product": "sku",
    "Customer": "customerId", "Order": "orderId", "Shipment": "shipmentId",
    "Review": "reviewId", "Promotion": "promoId", "BusinessRule": "ruleId",
}


def create_constraints(driver):
    print("Creating uniqueness constraints...")
    for label, key in UNIQUE_KEYS.items():
        driver.execute_query(
            f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS "
            f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE"
        )
    print(f"  {len(UNIQUE_KEYS)} constraints ready")


# ----------------------------------------------------------------------
# 2. The Cypher for each source file
#
#    Pattern used everywhere:
#       UNWIND $rows AS row          -> loop over the batch
#       MERGE (n:Label {key: ...})   -> find-or-create the node by its key
#       SET n.prop = ...             -> set/refresh the other properties
#       WITH ...  MATCH (other ...)  -> find the node the foreign key points to
#       MERGE (n)-[:REL]->(other)    -> find-or-create the relationship
# ----------------------------------------------------------------------

LOADERS = [
    # ---------- Master data ----------
    ("Region nodes", "regions.csv", {}, """
        UNWIND $rows AS row
        MERGE (:Region {name: row.name})
    """),
    ("Store nodes + IN_REGION", "stores.csv", {}, """
        UNWIND $rows AS row
        MERGE (s:Store {storeId: row.storeId})
        SET s.name = row.name, s.city = row.city
        WITH s, row
        MATCH (r:Region {name: row.region})          // region column = foreign key
        MERGE (s)-[:IN_REGION]->(r)
    """),
    ("Segment nodes", "segments.csv", {}, """
        UNWIND $rows AS row
        MERGE (s:Segment {name: row.name})
        SET s.description = row.description
    """),
    ("Supplier nodes", "suppliers.csv", {}, """
        UNWIND $rows AS row
        MERGE (s:Supplier {supplierId: row.supplierId})
        SET s.name = row.name, s.country = row.country
    """),
    # Category has no CSV of its own: we CREATE category nodes from the
    # distinct values of the products' "category" column (Decision 1 in the ontology).
    ("Product + Category + links", "products.csv", {"numbers": ["price"]}, """
        UNWIND $rows AS row
        MERGE (p:Product {sku: row.sku})
        SET p.name = row.name, p.price = row.price, p.unit = row.unit
        MERGE (c:Category {name: row.category})
        MERGE (p)-[:IN_CATEGORY]->(c)
        WITH p, row
        MATCH (s:Supplier {supplierId: row.supplierId})
        MERGE (p)-[:SUPPLIED_BY]->(s)
    """),
    ("SUBSTITUTE_FOR", "substitutes.csv", {}, """
        UNWIND $rows AS row
        MATCH (a:Product {sku: row.sku})
        MATCH (b:Product {sku: row.substituteForSku})
        MERGE (a)-[:SUBSTITUTE_FOR]->(b)
    """),
    ("Customer + BELONGS_TO", "customers.csv", {}, """
        UNWIND $rows AS row
        MERGE (c:Customer {customerId: row.customerId})
        SET c.name = row.name, c.city = row.city, c.joinedDate = date(row.joinedDate)
        WITH c, row
        MATCH (s:Segment {name: row.segment})
        MERGE (c)-[:BELONGS_TO]->(s)
    """),

    # ---------- Transactions (point of sale) ----------
    ("Order + PLACED + FROM_STORE", "orders.csv", {"numbers": ["total"]}, """
        UNWIND $rows AS row
        MERGE (o:Order {orderId: row.orderId})
        SET o.date = date(row.date), o.total = row.total
        WITH o, row
        MATCH (c:Customer {customerId: row.customerId})
        MATCH (s:Store {storeId: row.storeId})
        MERGE (c)-[:PLACED]->(o)
        MERGE (o)-[:FROM_STORE]->(s)
    """),
    # Facts that belong to a PAIR live on the relationship (Decision 4).
    ("CONTAINS (order lines)", "order_items.csv", {"numbers": ["unitPrice"], "integers": ["qty"]}, """
        UNWIND $rows AS row
        MATCH (o:Order {orderId: row.orderId})
        MATCH (p:Product {sku: row.sku})
        MERGE (o)-[r:CONTAINS]->(p)
        SET r.qty = row.qty, r.unitPrice = row.unitPrice
    """),

    # ---------- Warehouse ----------
    ("STOCKS (inventory)", "inventory.csv", {"integers": ["qty", "reorderLevel"]}, """
        UNWIND $rows AS row
        MATCH (s:Store {storeId: row.storeId})
        MATCH (p:Product {sku: row.sku})
        MERGE (s)-[r:STOCKS]->(p)
        SET r.qty = row.qty, r.reorderLevel = row.reorderLevel
    """),

    # ---------- Logistics: Shipment is an event NODE (reification, Decision 3) ----------
    ("Shipment + FROM + TO", "shipments.csv", {"integers": ["delayDays"]}, """
        UNWIND $rows AS row
        MERGE (sh:Shipment {shipmentId: row.shipmentId})
        SET sh.expectedDate = date(row.expectedDate),
            sh.deliveredDate = date(row.deliveredDate),
            sh.delayDays = row.delayDays
        WITH sh, row
        MATCH (sup:Supplier {supplierId: row.supplierId})
        MATCH (st:Store {storeId: row.storeId})
        MERGE (sh)-[:FROM]->(sup)
        MERGE (sh)-[:TO]->(st)
    """),
    ("CARRIES (shipment lines)", "shipment_items.csv", {"integers": ["qty"]}, """
        UNWIND $rows AS row
        MATCH (sh:Shipment {shipmentId: row.shipmentId})
        MATCH (p:Product {sku: row.sku})
        MERGE (sh)-[r:CARRIES]->(p)
        SET r.qty = row.qty
    """),

    # ---------- Reviews (contains free text = unstructured data) ----------
    ("Review + WROTE + ABOUT", "reviews.csv", {"integers": ["rating"]}, """
        UNWIND $rows AS row
        MERGE (rv:Review {reviewId: row.reviewId})
        SET rv.rating = row.rating, rv.text = row.text, rv.date = date(row.date)
        WITH rv, row
        MATCH (c:Customer {customerId: row.customerId})
        MATCH (p:Product {sku: row.sku})
        MERGE (c)-[:WROTE]->(rv)
        MERGE (rv)-[:ABOUT]->(p)
    """),

    # ---------- Marketing ----------
    ("Promotion + RUNS_IN", "promotions.csv", {"integers": ["discountPct"]}, """
        UNWIND $rows AS row
        MERGE (pr:Promotion {promoId: row.promoId})
        SET pr.name = row.name, pr.discountPct = row.discountPct,
            pr.startDate = date(row.startDate), pr.endDate = date(row.endDate)
        WITH pr, row
        MATCH (r:Region {name: row.region})
        MERGE (pr)-[:RUNS_IN]->(r)
    """),
    ("APPLIES_TO (promo products)", "promotion_products.csv", {}, """
        UNWIND $rows AS row
        MATCH (pr:Promotion {promoId: row.promoId})
        MATCH (p:Product {sku: row.sku})
        MERGE (pr)-[:APPLIES_TO]->(p)
    """),

    # ---------- Business rules as knowledge (Decision 6) ----------
    ("BusinessRule nodes", "business_rules.csv", {"numbers": ["threshold"]}, """
        UNWIND $rows AS row
        MERGE (b:BusinessRule {ruleId: row.ruleId})
        SET b.name = row.name, b.description = row.description, b.threshold = row.threshold
    """),
]

# Rules can depend on other rules - that is knowledge too.
RULE_LINKS = """
MATCH (risk:BusinessRule {ruleId: 'BR-STOCK-RISK'})
MATCH (rel:BusinessRule {ruleId: 'BR-SUPPLIER-RELIABILITY'})
MERGE (risk)-[:DEPENDS_ON]->(rel)
"""


# ----------------------------------------------------------------------
# 3. Report what is in the graph
# ----------------------------------------------------------------------

def print_summary(driver):
    print("\nWhat's in the graph now:")
    nodes, _, _ = driver.execute_query(
        "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY n DESC")
    for r in nodes:
        print(f"  (:{r['label']:<13}) {r['n']:>5}")
    rels, _, _ = driver.execute_query(
        "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY n DESC")
    for r in rels:
        print(f"  -[:{r['type']:<15}]-> {r['n']:>5}")
    print(f"\n  TOTAL: {sum(r['n'] for r in nodes)} nodes, {sum(r['n'] for r in rels)} relationships")


def main():
    driver = get_neo4j_driver()

    if "--reset" in sys.argv:
        print("Reset: deleting all nodes and relationships...")
        driver.execute_query("MATCH (n) DETACH DELETE n")   # DETACH = remove its relationships too

    create_constraints(driver)

    print("\nLoading data...")
    for label, filename, types, cypher in LOADERS:
        rows = read_csv(filename, **types)
        run_batched(driver, label, cypher, rows)
    driver.execute_query(RULE_LINKS)
    print("  linked BusinessRule DEPENDS_ON")

    print_summary(driver)
    driver.close()
    print("\nDone! Open Neo4j (console.neo4j.io -> your instance -> Query) to explore.")


if __name__ == "__main__":
    main()
