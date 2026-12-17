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

THE 5 TOOLS
    list_concepts()       -> which business concepts exist          (no LLM)
    get_context(concept)  -> tables, services, teams, APIs, rules   (no LLM)
    get_business_rules()  -> the company's agreed definitions       (no LLM)
    search_reviews(text)  -> reviews found by MEANING + their graph (Step 9, no LLM)
    ask_graph(question)   -> any question in plain English          (uses the LLM)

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
        "business rules apply. Use ask_graph for questions about the business data."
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
# Start the server. stdio = talk through stdin/stdout (see the top of the file).
# ----------------------------------------------------------------------
if __name__ == "__main__":
    server.run("stdio")
