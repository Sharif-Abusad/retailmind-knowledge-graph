"""
mcp_server.py - Step 8: let AI agents (like Claude Code) use the knowledge graph.

WHAT IS MCP?
    MCP (Model Context Protocol) is a standard "plug" between AI agents and tools.
    Think of it like USB: any agent that speaks MCP can use any MCP server.

        AI agent (Claude Code)  <--- MCP --->  this server  --->  Neo4j graph
           the CLIENT                          the SERVER

    The server offers TOOLS. A tool is just a Python function with a description.
    The agent reads the descriptions and DECIDES BY ITSELF which tool to call.
    That is the big difference from graph_qa.py, where the steps are fixed in code.

HOW THEY TALK (stdio)
    The agent starts this file as a program and sends messages through its
    input (stdin) and reads answers from its output (stdout).
    So this program must NEVER print() normal text to stdout - it would
    mix with the messages and break the connection. (That is why graph_qa.py
    prints its retry note to stderr.)

THE 8 TOOLS
    READ tools (look, change nothing):
    list_concepts()          -> which business concepts exist          (no LLM)
    get_context(concept)     -> tables, services, teams, APIs, rules   (no LLM)
    get_business_rules()     -> the company's agreed definitions       (no LLM)
    search_reviews(text)     -> reviews found by MEANING + their graph (Step 9, no LLM)
    ask_graph(question)      -> any question in plain English          (uses the LLM)
    find_stock_risks()       -> products about to run out (rule BR-STOCK-RISK)   (Step 12)
    list_reorder_requests()  -> the reorder requests created so far               (Step 12)

    ACTION tool (CHANGES the graph - Step 12):
    create_reorder_request(store_id, sku, qty, reason)
                             -> records "please reorder this" as a ReorderRequest node.
                                The agent (src/agent.py) asks a human to approve it first,
                                and stores who approved it (approvedBy) and, if the human
                                changed the quantity, the original one (editedFrom).

Run (from the project folder) - normally the AGENT starts it, not you:
    .venv/Scripts/python.exe -m src.mcp_server
Connected to Claude Code by the file .mcp.json in the project folder.
"""

from mcp.server.mcpserver import MCPServer

from src import vector_search
from src.aidlc_layer import CONTEXT_QUERY
from src.config import get_neo4j_driver
from src.graph_qa import GraphQA

# The server. The "instructions" text is shown to the agent, like a short manual.
server = MCPServer(
    name="retailmind",
    instructions=(
        "RetailMind is the company's Enterprise Knowledge Graph. Before writing code "
        "that touches a business concept (Inventory, Order, Supplier, ...), call "
        "get_context to learn which tables, services, teams, existing APIs and "
        "business rules apply. Use ask_graph for questions about the business data. "
        "create_reorder_request CHANGES data: only call it for risks found by find_stock_risks."
    ),
)


# ----------------------------------------------------------------------
# Connections are opened LAZILY: only when a tool needs them, once.
# So the server starts instantly, and the tests can put fakes in here.
# ----------------------------------------------------------------------
connections = {}


def get_driver():
    """Return the shared Neo4j driver (open it on first use)."""
    if "driver" not in connections:
        connections["driver"] = get_neo4j_driver()
    return connections["driver"]


def get_qa():
    """Return the shared GraphQA workflow (create it on first use)."""
    if "qa" not in connections:
        connections["qa"] = GraphQA()
    return connections["qa"]


def read(cypher, **params):
    """Run a READ-ONLY Cypher query and return the rows as plain dicts."""
    records, _, _ = get_driver().execute_query(cypher, routing_="r", **params)
    return [r.data() for r in records]


def write(cypher, **params):
    """Run a Cypher query that CHANGES data (only the action tool uses this)."""
    records, _, _ = get_driver().execute_query(cypher, **params)
    return [r.data() for r in records]


# ----------------------------------------------------------------------
# The tools. @server.tool() turns a normal function into an MCP tool.
# The DOCSTRING becomes the description the agent reads to decide
# when to call it - so it says WHEN to use the tool, not only what it does.
# The type hints (concept: str) tell the agent what arguments to send.
# ----------------------------------------------------------------------
@server.tool()
def list_concepts() -> list[str]:
    """List the business concepts the knowledge graph knows about
    (for example Inventory, Order, Supplier). Call this first if you are not
    sure which name to pass to get_context."""
    rows = read("MATCH (c:BusinessConcept) RETURN c.name AS name ORDER BY name")
    return [r["name"] for r in rows]


@server.tool()
def get_context(concept: str) -> dict:
    """Get everything you should know BEFORE writing code for a business concept:
    the database tables that store it, the services that own them, the teams to
    ask for review, the APIs that already exist (so you don't build them twice)
    and the business rules to follow. Example concept: "Inventory"."""
    rows = read(CONTEXT_QUERY, concept=concept)
    if not rows:
        # A helpful answer instead of an error: tell the agent the valid names
        return {"error": f"Unknown concept '{concept}'.",
                "validConcepts": list_concepts()}
    return rows[0]


@server.tool()
def get_business_rules() -> list[dict]:
    """Get the company's business rules: exact definitions of words like
    "unreliable supplier", "stock-out risk" or "price complaint", with their
    thresholds. Use them instead of guessing what these words mean."""
    return read("MATCH (b:BusinessRule) RETURN b.ruleId AS id, b.name AS name, "
                "b.description AS rule, b.threshold AS threshold ORDER BY id")


@server.tool()
def search_reviews(text: str, k: int = 5) -> list[dict]:
    """Find customer reviews by MEANING, not exact words. For example "too expensive"
    also finds "Overpriced" and "Too pricey". Each review comes with its product,
    category, supplier and customer from the graph. Use it for questions about
    what customers say or feel. k = how many reviews to return (default 5)."""
    return vector_search.search(get_driver(), text, k)


@server.tool()
def ask_graph(question: str) -> dict:
    """Ask any question about the retail business data in plain English, for
    example "Which suppliers are unreliable?" or "Which stores are low on Oat Milk?".
    Fact questions are answered with a Cypher query; questions about what
    customers say in reviews are answered with vector search (see "route").
    Returns the route, the query or search phrase, the rows and a short answer.
    Slower than the other tools because it uses an LLM."""
    return get_qa().answer(question)


# ----------------------------------------------------------------------
# Step 12: tools for the agent that TAKES ACTION (src/agent.py)
# ----------------------------------------------------------------------

# Rule BR-STOCK-RISK, read from the graph: stock below the reorder level
# AND the supplier is unreliable (on-time rate below BR-SUPPLIER-RELIABILITY).
# Same logic as GET /inventory/at-risk in api.py, plus a suggested quantity:
# refill up to 2 x the reorder level.
STOCK_RISK_QUERY = """
MATCH (rule:BusinessRule {ruleId: 'BR-SUPPLIER-RELIABILITY'})
MATCH (st:Store)-[k:STOCKS]->(p:Product)-[:SUPPLIED_BY]->(s:Supplier)
WHERE k.qty < k.reorderLevel
MATCH (sh:Shipment)-[:FROM]->(s)
WITH rule, st, k, p, s,
     toFloat(sum(CASE WHEN sh.delayDays = 0 THEN 1 ELSE 0 END)) / count(sh) AS onTime
WHERE onTime < rule.threshold
RETURN st.storeId AS storeId, st.name AS store, p.sku AS sku, p.name AS product,
       k.qty AS stock, k.reorderLevel AS reorderLevel,
       2 * k.reorderLevel - k.qty AS suggestedQty,
       s.name AS supplier, round(onTime * 100) AS supplierOnTimePct
ORDER BY stock
"""

# MERGE on requestId = "<store>-<sku>": asking twice for the same store and
# product does NOT create a second request (idempotent, like Step 3).
# ON CREATE sets the details only the first time.
CREATE_REQUEST_QUERY = """
MATCH (st:Store {storeId: $storeId})-[k:STOCKS]->(p:Product {sku: $sku})
MATCH (p)-[:SUPPLIED_BY]->(s:Supplier)
MERGE (r:ReorderRequest {requestId: $storeId + '-' + $sku})
ON CREATE SET r.qty = $qty, r.reason = $reason, r.status = 'pending',
              r.createdBy = 'retailmind-agent', r.createdAt = datetime(),
              r.approvedBy = $approvedBy,           // audit trail (Step 13):
              r.editedFrom = $editedFrom,           // who allowed it, what was changed
              r.isNew = true
ON MATCH SET r.isNew = false
MERGE (r)-[:AT_STORE]->(st)
MERGE (r)-[:FOR_PRODUCT]->(p)
MERGE (r)-[:ORDER_FROM]->(s)
WITH r, r.isNew AS isNew
REMOVE r.isNew
RETURN r.requestId AS requestId, r.qty AS qty, r.status AS status, isNew
"""


@server.tool()
def find_stock_risks() -> list[dict]:
    """Find products at stock-out risk, using business rule BR-STOCK-RISK:
    stock below the reorder level AND an unreliable supplier. Each row has the
    storeId, sku, current stock, reorder level, supplier and a suggestedQty
    to reorder. Use this before creating reorder requests."""
    return read(STOCK_RISK_QUERY)


@server.tool()
def create_reorder_request(store_id: str, sku: str, qty: int, reason: str,
                           approved_by: str = "", edited_from: int = 0) -> dict:
    """ACTION - this CHANGES the graph. Create a pending reorder request for one
    product in one store (it is recorded for the purchasing team to act on).
    store_id like "S02", sku like "P016", qty = units to order (use suggestedQty
    from find_stock_risks), reason = one short sentence why.
    approved_by and edited_from are filled in by the system after a human
    reviews the request: leave them out.
    Asking again for the same store and product does not create a duplicate."""
    if qty <= 0:
        return {"error": "qty must be more than 0."}
    rows = write(CREATE_REQUEST_QUERY, storeId=store_id, sku=sku, qty=qty, reason=reason,
                 approvedBy=approved_by or None,        # None = the property is not set
                 editedFrom=edited_from or None)
    if not rows:
        return {"error": f"Store '{store_id}' does not stock product '{sku}'. "
                         "Check the ids with find_stock_risks."}
    row = rows[0]
    row["message"] = ("Reorder request created." if row.pop("isNew")
                      else "A request for this store and product already exists; nothing new created.")
    return row


@server.tool()
def list_reorder_requests() -> list[dict]:
    """List the reorder requests created so far, with store, product, supplier,
    quantity, status and reason."""
    return read("""
        MATCH (r:ReorderRequest)-[:AT_STORE]->(st:Store)
        MATCH (r)-[:FOR_PRODUCT]->(p:Product)
        MATCH (r)-[:ORDER_FROM]->(s:Supplier)
        RETURN r.requestId AS requestId, st.name AS store, p.name AS product,
               s.name AS supplier, r.qty AS qty, r.status AS status, r.reason AS reason,
               r.approvedBy AS approvedBy, r.editedFrom AS editedFrom
        ORDER BY requestId""")


# ----------------------------------------------------------------------
# Start the server. stdio = talk through stdin/stdout (see the top of the file).
# ----------------------------------------------------------------------
if __name__ == "__main__":
    server.run("stdio")
