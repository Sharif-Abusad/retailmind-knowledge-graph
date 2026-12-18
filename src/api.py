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

STEP 13: ONE DOOR FOR QUESTIONS AND TASKS (bottom of this file)
    POST /agent         -> ask a question or give a task; the agent decides what to do
    POST /agent/decide  -> approve, edit or reject a change the agent wants to make
                           (HUMAN IN THE LOOP: nothing is written without it)
"""

import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from langchain_core.messages import HumanMessage
from langchain_groq import ChatGroq
from langgraph.types import Command
from mcp import Client
from pydantic import BaseModel

from src.agent import MAX_STEPS, MCP_SERVER, build_agent, run_until_pause
from src.aidlc_layer import CONTEXT_QUERY
from src.config import LLM_MODEL, get_neo4j_driver

# ----------------------------------------------------------------------
# Setup: open the connections ONCE when the server starts, close them at the end
# ----------------------------------------------------------------------
db = {}


@asynccontextmanager
async def lifespan(app):
    db["driver"] = get_neo4j_driver()   # runs at startup
    # Step 13: start our MCP server and build the agent once, for every request
    async with Client(MCP_SERVER) as mcp:
        tools = (await mcp.list_tools()).tools
        db["agent"] = build_agent(ChatGroq(model=LLM_MODEL, temperature=0), mcp, tools)
        db["threads"] = {}              # thread_id -> the message that started it
        yield                           # the server runs here
    db["driver"].close()                # runs at shutdown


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


# ======================================================================
# knowledge-service (Step 13): ONE DOOR for everything you want from the knowledge graph
#
#   POST /agent          {"message": "..."}  <- a question OR a task
#       The agent (src/agent.py) decides what to do and uses the MCP tools.
#         - A question ("Which suppliers are unreliable?") -> it reads the
#           graph and answers.                   status = "done"
#         - A task that CHANGES data ("Reorder the low-stock products")
#           -> it PAUSES before the change.      status = "waiting_for_human"
#
#   POST /agent/decide   {"thread_id": "...", "decision": "approve"}
#       Only needed when the agent is waiting. A web request cannot sit and
#       wait for a human to type, so the human's answer comes in this
#       second call (the thread_id is the ticket number of the paused task).
#       approve / edit (+ qty) / reject (+ reason). The agent then continues
#       from where it paused (LangGraph's checkpointer remembered everything).
# ======================================================================

class AgentMessage(BaseModel):
    message: str                # a question or a task, in plain English


class HumanDecision(BaseModel):
    thread_id: str
    decision: Literal["approve", "edit", "reject"]   # anything else -> 422
    qty: int | None = None      # only for "edit": the new quantity
    reason: str = ""            # for "reject": why (the agent is told)
    reviewer: str = "human"     # saved on the ReorderRequest as approvedBy


def agent_config(thread_id):
    """Which conversation to use: the checkpointer keeps one per thread_id."""
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": MAX_STEPS}


@app.post("/agent", tags=["knowledge-service"])
async def agent(body: AgentMessage):
    """Ask a question or give a task, in plain English. The agent reads the
    knowledge graph through MCP and answers. If the task CHANGES data, it
    pauses first (status "waiting_for_human"): answer with POST /agent/decide.
    Examples: {"message": "Which suppliers are unreliable?"}
              {"message": "Check for stock-out risks and reorder what is needed"}"""
    thread_id = uuid.uuid4().hex[:8]
    db["threads"][thread_id] = body.message
    result = await run_until_pause(db["agent"], {"messages": [HumanMessage(body.message)]},
                                   agent_config(thread_id))
    return {"thread_id": thread_id, "message": body.message, **result}


@app.post("/agent/decide", tags=["knowledge-service"])
async def agent_decide(body: HumanDecision):
    """The human's decision on the change a paused agent wants to make:
    {"thread_id": "...", "decision": "approve"}
    {"thread_id": "...", "decision": "edit", "qty": 30}
    {"thread_id": "...", "decision": "reject", "reason": "spinach is seasonal"}
    The agent then continues, and may pause again for its next change."""
    if body.thread_id not in db["threads"]:
        raise HTTPException(status_code=404, detail=f"Thread {body.thread_id} not found")
    config = agent_config(body.thread_id)
    state = await db["agent"].aget_state(config)
    if not state.interrupts:
        # 409 = "Conflict": the agent is not waiting for a decision
        raise HTTPException(status_code=409, detail="This agent is not waiting for a decision")
    if body.decision == "edit":
        if not body.qty or body.qty <= 0:
            raise HTTPException(status_code=400, detail="'edit' needs a qty above 0")
        if len(state.interrupts[0].value) != 1:
            raise HTTPException(status_code=400, detail="'edit' works on one action at a time")

    decision = body.model_dump(exclude={"thread_id"})
    result = await run_until_pause(db["agent"], Command(resume=decision), config)
    return {"thread_id": body.thread_id, "message": db["threads"][body.thread_id], **result}
