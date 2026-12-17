"""
api.py - STEP 5: real REST APIs built with FastAPI, reading from the knowledge graph.

Start the server:
    .venv/Scripts/python.exe -m uvicorn api:app --app-dir src --reload

Then open in your browser:
    http://127.0.0.1:8000/docs      <- interactive page to try every API

WHAT IS FASTAPI?
    A Python library for building web APIs. You write a normal Python
    function and put a "decorator" on top, like  @app.get("/inventory/{sku}").
    FastAPI then:
      - calls your function when someone visits that URL,
      - turns your return value (dict / list) into JSON,
      - builds the /docs page automatically.

HOW THIS CONNECTS TO THE GRAPH
    1. Every endpoint below runs a Cypher query on Neo4j.
    2. Every endpoint is ALSO described in the graph as an (:API) node
       (see aidlc_layer.py), with its service, team, tables and rules.
       So an AI agent can discover these APIs before writing new code.
    3. The "tags" (inventory-service, supplier-service, ...) group the
       endpoints on the /docs page by the SERVICE that owns them.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

from src.graph_qa import GraphQA
from src.aidlc_layer import CONTEXT_QUERY
from src.config import get_neo4j_driver

# ----------------------------------------------------------------------
# Setup: open ONE Neo4j connection when the server starts, close it at the end
# ----------------------------------------------------------------------
db = {}


@asynccontextmanager
async def lifespan(app):
    db["driver"] = get_neo4j_driver()   # runs at startup
    db["qa"] = GraphQA()                # Text2Cypher workflow (reads schema + rules once)
    yield                               # the server runs here
    db["qa"].close()                    # runs at shutdown
    db["driver"].close()


app = FastAPI(
    title="RetailMind API",
    description="Retail APIs backed by the RetailMind Enterprise Knowledge Graph",
    lifespan=lifespan,
)


def run(cypher, **params):
    """Run a Cypher query and return the rows as a list of plain dicts (-> JSON)."""
    records, _, _ = db["driver"].execute_query(cypher, **params)
    return [r.data() for r in records]


# ======================================================================
# inventory-service
# NOTE: "/inventory/at-risk" must come BEFORE "/inventory/{sku}".
# FastAPI checks routes top to bottom, and "{sku}" would otherwise
# match the word "at-risk" as if it were a product code.
# ======================================================================

@app.get("/inventory/at-risk", tags=["inventory-service"])
def get_at_risk_inventory():
    """Products at stock-out risk. Implements business rule BR-STOCK-RISK."""
    return run("""
        MATCH (rule:BusinessRule {ruleId: 'BR-SUPPLIER-RELIABILITY'})
        MATCH (st:Store)-[k:STOCKS]->(p:Product)-[:SUPPLIED_BY]->(s:Supplier)
        WHERE k.qty < k.reorderLevel
        MATCH (sh:Shipment)-[:FROM]->(s)
        WITH rule, st, k, p, s,
             toFloat(sum(CASE WHEN sh.delayDays = 0 THEN 1 ELSE 0 END)) / count(sh) AS onTime
        WHERE onTime < rule.threshold                       // the rule, read from the graph
        RETURN st.name AS store, p.sku AS sku, p.name AS product,
               k.qty AS stock, k.reorderLevel AS reorderLevel,
               s.name AS supplier, round(onTime * 100) AS supplierOnTimePct,
               [(alt:Product)-[:SUBSTITUTE_FOR]->(p) | alt.name] AS substitutes
        ORDER BY stock
    """)


@app.get("/inventory/{sku}", tags=["inventory-service"])
def get_inventory(sku: str):
    """Stock of one product in every store. Example sku: P017 (Oat Milk)."""
    rows = run("""
        MATCH (st:Store)-[k:STOCKS]->(p:Product {sku: $sku})
        RETURN p.name AS product, st.name AS store, k.qty AS stock,
               k.reorderLevel AS reorderLevel, k.qty < k.reorderLevel AS belowReorder
        ORDER BY stock
    """, sku=sku)
    if not rows:
        # 404 = "Not Found", the standard HTTP answer for an unknown id
        raise HTTPException(status_code=404, detail=f"Product {sku} not found")
    return rows


# ======================================================================
# supplier-service
# ======================================================================

@app.get("/suppliers/{supplier_id}/reliability", tags=["supplier-service"])
def get_supplier_reliability(supplier_id: str):
    """On-time delivery rate of a supplier. Implements BR-SUPPLIER-RELIABILITY.
    Example supplier_id: SUP03 (GreenFarm Co)."""
    rows = run("""
        MATCH (rule:BusinessRule {ruleId: 'BR-SUPPLIER-RELIABILITY'})
        MATCH (sh:Shipment)-[:FROM]->(s:Supplier {supplierId: $id})
        WITH rule, s, count(sh) AS shipments,
             sum(CASE WHEN sh.delayDays = 0 THEN 1 ELSE 0 END) AS onTime
        RETURN s.name AS supplier, shipments, onTime AS onTimeShipments,
               round(100.0 * onTime / shipments) AS onTimePct,
               CASE WHEN toFloat(onTime) / shipments < rule.threshold
                    THEN 'UNRELIABLE' ELSE 'RELIABLE' END AS verdict
    """, id=supplier_id)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Supplier {supplier_id} not found")
    return rows[0]


# ======================================================================
# order-service
# ======================================================================

@app.get("/orders/revenue-by-region", tags=["order-service"])
def get_revenue_by_region():
    """Revenue per region, October vs November."""
    return run("""
        MATCH (o:Order)-[:FROM_STORE]->(:Store)-[:IN_REGION]->(r:Region)
        WITH r.name AS region,
             sum(CASE WHEN o.date.month = 10 THEN o.total ELSE 0 END) AS oct,
             sum(CASE WHEN o.date.month = 11 THEN o.total ELSE 0 END) AS nov
        RETURN region, round(oct, 2) AS october, round(nov, 2) AS november,
               round(100 * (nov - oct) / oct) AS changePct
        ORDER BY changePct
    """)


# ======================================================================
# review-service
# ======================================================================

@app.get("/reviews/price-complaints", tags=["review-service"])
def get_price_complaints():
    """Products whose low-star reviews complain about price. Implements BR-PRICE-COMPLAINT."""
    return run("""
        MATCH (rule:BusinessRule {ruleId: 'BR-PRICE-COMPLAINT'})
        MATCH (rv:Review)-[:ABOUT]->(p:Product)
        WHERE rv.rating <= 2 AND rv.text =~ '(?i).*(price|expensive|pricey|overpriced).*'
        WITH rule, p, count(rv) AS complaints
        WHERE complaints >= rule.threshold
        RETURN p.name AS product, p.price AS price, complaints,
               [(alt:Product)-[:SUBSTITUTE_FOR]->(p) WHERE alt.price < p.price
                | alt.name] AS cheaperOptions
    """)


# ======================================================================
# knowledge-service  <- the endpoint an AIDLC agent would call
# ======================================================================

@app.get("/context/{concept}", tags=["knowledge-service"])
def get_context(concept: str):
    """Everything an AI coding agent should know before touching a business concept:
    tables, services, owning teams, existing APIs and business rules.
    Try: Inventory, Supplier, Order, Review, Product, Shipment, Promotion."""
    rows = run(CONTEXT_QUERY, concept=concept)
    if not rows:
        raise HTTPException(status_code=404, detail=f"Concept '{concept}' not found")
    return rows[0]


# The shape of the request body for /ask. Pydantic checks it for us:
# if "question" is missing, FastAPI answers 422 (invalid request) automatically.
class Question(BaseModel):
    question: str


# POST (not GET) because the client SENDS data: a question in the request body.
@app.post("/ask", tags=["knowledge-service"])
def ask(body: Question):
    """Ask the knowledge graph anything in plain English (src/graph_qa.py).
    The LLM picks the tool (Step 11): Cypher for facts, vector search for what
    customers say in reviews. Returns the route, the Cypher or search phrase,
    the rows and a plain-English answer.
    Example: {"question": "Which suppliers are unreliable?"}"""
    return db["qa"].answer(body.question)
