"""
aidlc_layer.py - STEP 5: add the TECHNICAL layer to the knowledge graph.

Run:   .venv/Scripts/python.exe src/aidlc_layer.py

WHY THIS STEP EXISTS
    Until now the graph described the BUSINESS (products, stores, suppliers).
    An AI coding agent (an "AIDLC agent") also needs to know the SOFTWARE:
        - which SERVICE handles inventory?
        - which TABLE stores stock?
        - which API already exists, so I don't build it twice?
        - which TEAM do I ask for a review?
        - which BUSINESS RULE must my code follow?
    This script adds those answers to the graph and CONNECTS them to the
    business layer. That connection is what turns "documentation" into
    "context an AI agent can query".

THE NEW PART OF THE ONTOLOGY (5 new node types)

    (Team) <-MAINTAINED_BY- (Service) -OWNS-> (Table) -STORES-> (BusinessConcept)
                               ^                ^
                           PART_OF            READS
                               |                |
                             (API) -------------+
                               ^
                         IMPLEMENTED_IN
                               |
                        (BusinessRule) -CONCERNS-> (BusinessConcept)

    The APIs here are REAL: they exist in src/api.py (FastAPI).
    Each API node remembers the Python function ("handler") that runs it.
"""

from src.config import get_neo4j_driver

# ======================================================================
# 1. THE FACTS - written as simple Python lists so they are easy to read
# ======================================================================

# Business concepts = the bridge between the business layer and the software.
# "inGraphAs" tells an agent where this concept lives in the business graph.
CONCEPTS = [
    # name,        inGraphAs
    ("Product",   "(:Product)"),
    ("Inventory", "(:Store)-[:STOCKS {qty, reorderLevel}]->(:Product)"),
    ("Supplier",  "(:Supplier)"),
    ("Shipment",  "(:Shipment)-[:FROM]->(:Supplier)"),
    ("Order",     "(:Customer)-[:PLACED]->(:Order)-[:CONTAINS]->(:Product)"),
    ("Review",    "(:Review)-[:ABOUT]->(:Product)"),
    ("Promotion", "(:Promotion)-[:APPLIES_TO]->(:Product)"),
]

TEAMS = ["Supply Chain Tech", "Sales Platform", "Customer Insights", "AI Platform"]

SERVICES = [
    # service name,        team that maintains it,  short description
    ("inventory-service", "Supply Chain Tech", "Stock levels per store and product"),
    ("supplier-service",  "Supply Chain Tech", "Suppliers and their shipments"),
    ("order-service",     "Sales Platform",    "Orders, order lines and promotions"),
    ("review-service",    "Customer Insights", "Customer reviews and ratings"),
    ("knowledge-service", "AI Platform",       "Serves context from the knowledge graph to AI agents"),
]

TABLES = [
    # table name,      owned by service,     stores which concept
    ("products",       "inventory-service", "Product"),
    ("stock_levels",   "inventory-service", "Inventory"),
    ("suppliers",      "supplier-service",  "Supplier"),
    ("shipments",      "supplier-service",  "Shipment"),
    ("orders",         "order-service",     "Order"),
    ("order_items",    "order-service",     "Order"),
    ("promotions",     "order-service",     "Promotion"),
    ("reviews",        "review-service",    "Review"),
]

# These match the endpoints in src/api.py EXACTLY (method + path + function).
APIS = [
    # endpoint,                                 service,             handler (function in api.py),  tables it reads
    ("GET /inventory/at-risk",                  "inventory-service", "get_at_risk_inventory",      ["stock_levels", "products", "suppliers", "shipments"]),
    ("GET /inventory/{sku}",                    "inventory-service", "get_inventory",              ["stock_levels", "products"]),
    ("GET /suppliers/{supplier_id}/reliability", "supplier-service", "get_supplier_reliability",   ["suppliers", "shipments"]),
    ("GET /orders/revenue-by-region",           "order-service",     "get_revenue_by_region",      ["orders", "order_items"]),
    ("GET /reviews/price-complaints",           "review-service",    "get_price_complaints",       ["reviews", "products"]),
    ("GET /context/{concept}",                  "knowledge-service", "get_context",                []),
    ("POST /agent",                             "knowledge-service", "agent",                      []),
    ("POST /agent/decide",                      "knowledge-service", "agent_decide",               []),
]

# Which business rule is about which concept, and which API implements it.
RULES = [
    # ruleId,                   concerns concepts,          implemented in API
    ("BR-SUPPLIER-RELIABILITY", ["Supplier", "Shipment"],   "GET /suppliers/{supplier_id}/reliability"),
    ("BR-STOCK-RISK",           ["Inventory", "Supplier"],  "GET /inventory/at-risk"),
    ("BR-PRICE-COMPLAINT",      ["Review", "Product"],      "GET /reviews/price-complaints"),
]


# ======================================================================
# 2. LOAD THE FACTS INTO NEO4J (same MERGE pattern as Step 3)
# ======================================================================

def load(driver):
    q = driver.execute_query   # short alias to keep lines readable

    # Unique keys, so re-running never creates duplicates (idempotent)
    for label, key in [("BusinessConcept", "name"), ("Team", "name"), ("Service", "name"),
                       ("Table", "name"), ("API", "endpoint")]:
        q(f"CREATE CONSTRAINT {label.lower()}_{key} IF NOT EXISTS "
          f"FOR (n:{label}) REQUIRE n.{key} IS UNIQUE")

    for name, in_graph_as in CONCEPTS:
        q("MERGE (c:BusinessConcept {name: $name}) SET c.inGraphAs = $g",
          name=name, g=in_graph_as)

    for team in TEAMS:
        q("MERGE (:Team {name: $name})", name=team)

    for name, team, desc in SERVICES:
        q("""
            MERGE (s:Service {name: $name}) SET s.description = $desc
            WITH s
            MATCH (t:Team {name: $team})
            MERGE (s)-[:MAINTAINED_BY]->(t)
        """, name=name, team=team, desc=desc)

    for name, service, concept in TABLES:
        q("""
            MERGE (t:Table {name: $name})
            WITH t
            MATCH (s:Service {name: $service})
            MATCH (c:BusinessConcept {name: $concept})
            MERGE (s)-[:OWNS]->(t)
            MERGE (t)-[:STORES]->(c)
        """, name=name, service=service, concept=concept)

    for endpoint, service, handler, tables in APIS:
        method, path = endpoint.split(" ", 1)
        q("""
            MERGE (a:API {endpoint: $endpoint})
            SET a.method = $method, a.path = $path,
                a.handler = $handler, a.file = 'src/api.py'
            WITH a
            MATCH (s:Service {name: $service})
            MERGE (a)-[:PART_OF]->(s)
            WITH a
            UNWIND $tables AS tableName          // one READS arrow per table
            MATCH (t:Table {name: tableName})
            MERGE (a)-[:READS]->(t)
        """, endpoint=endpoint, method=method, path=path, handler=handler,
          service=service, tables=tables)

    # Connect the EXISTING business rules (from Step 3) to the new layer
    for rule_id, concepts, endpoint in RULES:
        q("""
            MATCH (r:BusinessRule {ruleId: $ruleId})
            MATCH (a:API {endpoint: $endpoint})
            MERGE (r)-[:IMPLEMENTED_IN]->(a)
            WITH r
            UNWIND $concepts AS conceptName
            MATCH (c:BusinessConcept {name: conceptName})
            MERGE (r)-[:CONCERNS]->(c)
        """, ruleId=rule_id, endpoint=endpoint, concepts=concepts)


# ======================================================================
# 3. THE AIDLC QUESTION - "what do I need to know before coding X?"
#    (This same query is served by the API:  GET /context/{concept})
# ======================================================================

CONTEXT_QUERY = """
MATCH (c:BusinessConcept {name: $concept})
RETURN
  c.name      AS concept,
  c.inGraphAs AS inGraphAs,
  // COLLECT { ... } runs a small sub-query and returns its rows as a list
  COLLECT { MATCH (t:Table)-[:STORES]->(c) RETURN t.name }                       AS tables,
  COLLECT { MATCH (s:Service)-[:OWNS]->(:Table)-[:STORES]->(c)
            RETURN DISTINCT s.name }                                             AS services,
  COLLECT { MATCH (s:Service)-[:OWNS]->(:Table)-[:STORES]->(c)
            MATCH (s)-[:MAINTAINED_BY]->(team:Team)
            RETURN DISTINCT team.name }                                          AS teams,
  COLLECT { MATCH (a:API)-[:READS]->(:Table)-[:STORES]->(c)
            RETURN DISTINCT a.endpoint + '  -> ' + a.file + ':' + a.handler }    AS existingApis,
  COLLECT { MATCH (r:BusinessRule)-[:CONCERNS]->(c)
            RETURN r.ruleId + ': ' + r.description }                             AS rules
"""


def main():
    driver = get_neo4j_driver()
    print("Adding the technical (AIDLC) layer...")
    load(driver)

    counts, _, _ = driver.execute_query("""
        MATCH (n) WHERE n:BusinessConcept OR n:Team OR n:Service OR n:Table OR n:API
        RETURN labels(n)[0] AS label, count(*) AS n ORDER BY label
    """)
    for r in counts:
        print(f"  (:{r['label']:<15}) {r['n']}")

    # Simulate an AIDLC agent preparing to build a feature
    print('\nAIDLC agent asks: "I must build a LOW-STOCK ALERT. What context do I need?"')
    print("-> It looks up the concept 'Inventory' in the knowledge graph:\n")
    records, _, _ = driver.execute_query(CONTEXT_QUERY, concept="Inventory")
    for key, value in records[0].items():
        print(f"  {key}:")
        for item in (value if isinstance(value, list) else [value]):
            print(f"     - {item}")
    driver.close()


if __name__ == "__main__":
    main()
