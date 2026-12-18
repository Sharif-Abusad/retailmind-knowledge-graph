# RetailMind: a retail Enterprise Knowledge Graph

RetailMind is a small **Enterprise Knowledge Graph (EKG)** for a made-up grocery
retailer, built in **Neo4j**. It connects two worlds in one graph:

- the **business**: regions, stores, customers, products, suppliers, orders, shipments, reviews, promotions, business rules
- the **software**: database tables, services, APIs and teams, linked to the business concepts they serve

**Why:** the enterprise is building **AIDLC agents**: AI agents that help design,
code and test software. They know how to code but not how *this company* works.
The EKG gives them that context. For example, the request *"build a low-stock alert"*
returns the right table, service, owning team, existing APIs and business rule.

| | |
|---|---|
| Graph size | 656 nodes, 2,943 relationships, 17 node types, 24 relationship types |
| Stack | Python 3.13, Neo4j Aura Free, FastAPI, Groq LLM (`openai/gpt-oss-120b`) |
| Architecture | GraphRAG: Text2Cypher (the LLM writes Cypher) + vector search on reviews that then follows the graph |

![RetailMind graph schema](docs/images/graph_schema.png)

*The graph schema, drawn from live counts. The blue boxes are the business layer and the purple boxes the software layer. The orange BusinessRule node links the two: each rule points to the API that implements it.*

---

## Architecture

```
        Apps / AIDLC agents               People and AI agents (plain English)
                |                                       |
                v                                       v
   +---------------------------+     +-------------------------------------------+
   |  api.py (FastAPI)         |     |  POST /agent  {"message": "..."}          |
   |  6 fixed GET endpoints    |     |  one door for QUESTIONS and TASKS         |
   +---------------------------+     |                                           |
                |                    |  agent.py (LangGraph + Groq LLM)          |
                |                    |  think -> pick a tool -> look -> think    |
                |                    |  wants to CHANGE data? -> pause, wait for |
                |                    |  POST /agent/decide (approve/edit/reject) |
                |                    +-------------------------------------------+
                |                                       |  MCP
                |                    +-------------------------------------------+
                |                    |  mcp_server.py: 8 tools                   |
                |                    |  ask_graph -> graph_qa.py (Text2Cypher)   |
                |                    |  search_reviews -> vector_search.py       |
                |                    |  find_stock_risks, create_reorder_request |
                |                    +-------------------------------------------+
                |  Cypher                               |  Cypher
                v                                       v
   +---------------------------------------------------------------------+
   |                    Neo4j Aura knowledge graph                       |
   |   Business layer (625 nodes)      |   Technical / AIDLC layer (31)  |
   |   Store, Product, Supplier,       |   BusinessConcept, Table,       |
   |   Order, Customer, Review, ...    |   Service, API, Team            |
   +---------------------------------------------------------------------+
                  ^                                         ^
                  | load_graph.py / generic_loader.py       | aidlc_layer.py
   data/*.csv (16 files, 2,387 rows)  <-- generate_data.py
```

**Two ways to use the graph:**

| | Fixed APIs (`GET ...`) | The agent (`POST /agent`) |
|---|---|---|
| For | Known, repeated questions | Any question, or a task |
| Answers | Exact, fast, the same every time | The LLM decides which tools to use; every step is shown |
| Can change data? | No | Yes, only after a human approves (`POST /agent/decide`) |
| LLM used? | No | Yes (Groq) |

---

## Folder structure

```
knowledge-graph/
├── .env                  your secrets (never shared, in .gitignore)
├── .env.example          template for .env
├── .vscode/settings.json tells VS Code that the modules live in src/
├── requirements.txt      Python libraries
├── data/                 the 16 generated CSV files (+ rule_links.csv, sample_hr/)
├── mappings/             Step 10: CSV -> graph mappings (retail.yaml, hr.yaml)
├── docs/
│   ├── 01_data_info_knowledge.md   data vs information vs knowledge (DIKW)
│   ├── 02_ontology.md              node and relationship design
│   ├── 03_dataset_guide.md         every CSV, how it became the graph, depth proof
│   ├── demo_views.md               visual queries for Neo4j Browser
│   └── images/                     screenshots used in this README
├── notebooks/
│   └── llm_experiments.ipynb       5 LLM experiments, run before writing graph_qa.py
├── src/
│   ├── config.py         reads .env, opens the Neo4j and Groq connections
│   ├── check_setup.py    Step 0: tests both connections
│   ├── generate_data.py  Step 2: creates the CSVs
│   ├── load_graph.py     Step 3: CSVs into Neo4j
│   ├── demo_queries.py   Step 4: 4 multi-hop business questions
│   ├── aidlc_layer.py    Step 5: adds the software layer (tables, services, APIs, teams)
│   ├── api.py            Step 5: FastAPI endpoints (+ POST /agent, Step 13)
│   ├── graph_qa.py       Step 6: Text2Cypher Q&A workflow
│   ├── mcp_server.py     Step 8: MCP server, so AI agents can use the graph
│   ├── vector_search.py  Step 9: search reviews by meaning, then follow the graph
│   ├── generic_loader.py Step 10: load ANY CSVs from a mapping file
│   └── agent.py          Steps 12-13: LangGraph agent: MCP tools, actions, human in the loop
├── .mcp.json             connects the MCP server to Claude Code
└── tests/                offline tests (fake Neo4j + fake LLM, no keys needed)
```

---

## Setup (once)

You need Python 3.11+, a free [Neo4j Aura](https://neo4j.com/cloud/aura-free/) instance
and a free [Groq API key](https://console.groq.com/keys).

```bash
# 1. Create a virtual environment and install the libraries
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt

# 2. Copy .env.example to .env and fill in your Neo4j and Groq values

# 3. Check that both connections work
.venv/Scripts/python.exe src/check_setup.py
```

## Build the graph

```bash
.venv/Scripts/python.exe src/generate_data.py         # 16 CSVs into data/
.venv/Scripts/python.exe src/load_graph.py --reset    # business layer into Neo4j
#   or, the same graph from config:  python -m src.generic_loader mappings/retail.yaml --reset
.venv/Scripts/python.exe -m src.aidlc_layer          # software layer into Neo4j
.venv/Scripts/python.exe src/demo_queries.py          # 4 multi-hop demo questions
.venv/Scripts/python.exe -m src.vector_search         # embeddings + vector index (Step 9)
```

All loaders use `MERGE`, so running them again does not create duplicates.

## Use it

**Ask in plain English (command line):**

```bash
.venv/Scripts/python.exe -m src.graph_qa "Which suppliers are unreliable?"
.venv/Scripts/python.exe -m src.graph_qa         # interactive mode, type 'exit' to stop
```

**Start the API** (run from the project folder):

```bash
.venv/Scripts/python.exe -m uvicorn src.api:app --reload
```

Then open **http://127.0.0.1:8000/docs** to try every endpoint in the browser.

![RetailMind API docs](docs/images/api_docs.png)

| Endpoint | What it answers |
|---|---|
| `GET /inventory/at-risk` | Which store-product pairs are at risk of running out |
| `GET /inventory/{sku}` | Stock of one product in every store, e.g. `P017` |
| `GET /suppliers/{supplier_id}/reliability` | A supplier's on-time delivery rate, e.g. `SUP03` |
| `GET /orders/revenue-by-region` | Revenue per region, October vs November |
| `GET /reviews/price-complaints` | Products whose low-star reviews complain about price |
| `GET /context/{concept}` | **AIDLC context**: tables, services, teams, APIs and rules for a concept, e.g. `Inventory` |
| `POST /agent` | **Any question or task** in plain English, body `{"message": "..."}` (see below) |
| `POST /agent/decide` | Approve, edit or reject a change the agent wants to make |

Example:

```bash
curl -X POST http://127.0.0.1:8000/agent -H "Content-Type: application/json" \
     -d "{\"message\": \"Which team maintains the service that owns the orders table?\"}"
```

Keep the message on one line: a line break inside the JSON string gives a 422 error.

---

## Use with AI agents (MCP)

**MCP (Model Context Protocol)** is a standard plug between AI agents and tools.
`src/mcp_server.py` offers the knowledge graph as 8 tools. The agent reads each
tool's description and **decides by itself** which one to call:

| Tool | What the agent gets | Uses the LLM? |
|---|---|---|
| `list_concepts()` | The business concepts it can ask about | No |
| `get_context(concept)` | Tables, services, teams, existing APIs and rules for a concept | No |
| `get_business_rules()` | The exact definitions, like "unreliable = under 80% on time" | No |
| `search_reviews(text)` | Reviews found by meaning, with their product, supplier and customer | No |
| `ask_graph(question)` | Any question in plain English (uses graph_qa: Cypher or vector search) | Yes |
| `find_stock_risks()` | Products about to run out (rule BR-STOCK-RISK), with a suggested quantity | No |
| `create_reorder_request(store_id, sku, qty, reason)` | **ACTION**: creates a pending `ReorderRequest` node in the graph | No |
| `list_reorder_requests()` | The reorder requests created so far | No |

**Use it in Claude Code:** open Claude Code in this project folder. The file `.mcp.json`
tells it how to start the server, and it asks you once to approve `retailmind`.
Then try:

> I need to build a low-stock alert. What should I know first?

The agent calls `get_context("Inventory")` and learns the table (`stock_levels`),
the service (`inventory-service`), the team (`Supply Chain Tech`), the API that
already exists (`GET /inventory/at-risk`) and the stock-out rule. This is the
AIDLC idea: the graph gives the coding agent the company's context.

---

## The agent: one door for questions and tasks (LangGraph, Steps 12-13)

`src/agent.py` is a real **agent**: the LLM decides which MCP tool to call next, looks at
the result, and decides again until it is done. It **answers questions** (with `ask_graph`,
`search_reviews`, ...) and **does tasks** that change data, but every change needs a human.

```
START --> [agent] --no tool needed-----------------------------> END (final answer)
            ^   |
            |   +--read tool------------------------> [tools] --+
            |   |                                               |
            |   +--ACTION tool--> [approve] --approve/edit--> [tools]
            |                        |                          |
            +-------- reject --------+--------------------------+
```

- **[agent]**: the Groq LLM picks the next tool, or gives the final answer.
- **[approve]**: LangGraph `interrupt()` pauses the graph before any tool that changes data.
- **[tools]**: the tools run through **MCP**. The agent starts `mcp_server.py` and uses its tools like any MCP client.

### Human in the loop

| Decision | What happens |
|---|---|
| **approve** | The change runs as planned |
| **edit** | The human changes the quantity first (e.g. 46 -> 30), then it runs |
| **reject** + reason | Nothing is written. The agent is told why, does not retry, and mentions it in its summary |

Each ReorderRequest stores the decision: `approvedBy` (who) and `editedFrom` (the agent's
quantity, if a human changed it). That is an audit trail of who allowed what.

### From the API

```
POST /agent          {"message": "Which suppliers are unreliable?"}
  -> status "done", answer: "GreenFarm Co ..."                       (one call)

POST /agent          {"message": "Check for stock-out risks and reorder what is needed"}
  -> status "waiting_for_human", thread_id "fc9bf413", pending_actions: Oat Milk qty 46
POST /agent/decide   {"thread_id": "fc9bf413", "decision": "edit", "qty": 30}
  -> runs with 30, waits again for Organic Spinach qty 34
POST /agent/decide   {"thread_id": "fc9bf413", "decision": "reject", "reason": "spinach is seasonal"}
  -> status "done", answer: "Created 1 request (30 units); spinach skipped: seasonal"
```

Why a second endpoint? A web request cannot wait for a human to type. So the agent pauses,
returns a `thread_id` (a ticket number), and continues when the decision arrives. LangGraph's
checkpointer remembers where it stopped. Errors: 404 unknown thread, 409 not waiting,
400 "edit" without a qty, 422 an unknown decision.
Paused threads live in memory, so they are lost when the server restarts. Production would
use a database checkpointer.

### From the terminal

```bash
python -m src.agent "Check for stock-out risks and reorder what is needed"
```
```
[AGENT decides] call find_stock_risks({})
[TOOL RESULT from find_stock_risks] Oat Milk @ Eastwood: stock 4 < 25, ... suggestedQty 46
[AGENT decides] call create_reorder_request({"store_id": "S04", "sku": "P017", "qty": 46, ...})
[HUMAN DECISION NEEDED] Your decision (y = approve / n = reject / e = edit qty): e
New quantity: 30
[HUMAN approved] create_reorder_request({... "qty": 30, "edited_from": 46, ...})
[TOOL RESULT from create_reorder_request] Reorder request created.
...
[FINAL ANSWER] ...
```

Requests use `MERGE`, so asking twice for the same store and product never creates a duplicate.
The agent talks to MCP with the `mcp` client directly: `langchain-mcp-adapters` requires
`mcp` 1.x, and this server uses 2.x.

---

## Search by meaning (vector search, Step 9)

Cypher finds **exact words**. A search for "price" misses *"Too pricey"* and
*"Overpriced"*. Vector search finds text by **meaning**:

1. **Embed.** A small local model (`fastembed`, free, no API key) turns each review into
   384 numbers that capture its meaning. Similar meaning gives similar numbers.
2. **Index.** The numbers are stored on the Review nodes in Neo4j's built-in **vector index**,
   so no separate vector database is needed.
3. **Search, then follow the graph.** Find the closest reviews (the *RAG* part), then follow
   the arrows to product, category, supplier and customer (the *Graph* part).
   Together, that is **GraphRAG**.

```bash
.venv/Scripts/python.exe -m src.vector_search "customers complaining about the cost"
```
```
0.843  2*  Good taste but the price is ridiculous.   -> Premium Almond Butter (Pantry, supplier NutriPlant Foods)
0.838  1*  Too pricey, switching to a cheaper option. -> Premium Almond Butter (Pantry, supplier NutriPlant Foods)
0.832  2*  A bit expensive.                          -> Cold Brew Coffee (Beverages, supplier PureSpring Beverages)
```
The word "cost" is in none of these reviews: the match is by meaning. The search always
returns the *k* closest reviews, even when they are only loosely related, so check the
similarity score.

---

## Load any CSV with a mapping file (Step 10)

**Is the CSV-to-graph conversion hardcoded or automatic?** Two parts:

| Part | Who does it |
|---|---|
| **The mapping**: which CSV is a node, which column points to which node | **A human** (this is the ontology design; Neo4j cannot guess business meaning) |
| **The loading**: reading rows, writing Cypher, creating nodes and arrows | **Automatic** |

`src/load_graph.py` (Step 3) writes the mapping **as Cypher code**, one block per CSV.
`src/generic_loader.py` (Step 10) reads the mapping from a **YAML file** and **writes the
Cypher itself** from 3 templates: a constraint, a node `MERGE` and a relationship `MERGE`.
New CSVs need only a new mapping file, with no new code.

```yaml
nodes:
  - {file: orders.csv, label: Order, key: orderId, properties: [date, total],
     types: {date: date, total: float}}
relationships:            # a foreign-key column becomes an arrow
  - {file: orders.csv, from: Customer, from_column: customerId, type: PLACED, to: Order, to_column: orderId}
```

```bash
python -m src.generic_loader mappings/retail.yaml --dry-run   # show the generated Cypher only
python -m src.generic_loader mappings/retail.yaml --reset     # load (then re-run aidlc_layer + vector_search)
python -m src.generic_loader mappings/hr.yaml --dry-run       # a different dataset, zero new code
```

To write a mapping for new CSVs, answer 6 questions per file:

1. **What is one row?** It becomes a node label (`orders.csv` -> `Order`).
2. **Which column is the unique ID?** It becomes the `key` (constraint + `MERGE`).
3. **Which columns point to another file's ID?** Each becomes a relationship.
4. **Is the file just two IDs (+ numbers)?** It's a link table, so it becomes arrows with properties.
5. **Is a repeated text value worth exploring?** Make it its own node (`category` -> `Category`).
6. **Everything else** becomes a property.

Checked: loading `retail.yaml` gives **exactly** the same node and relationship counts and
types as `load_graph.py`. Before loading, the mapping is checked (files, columns, labels),
and every problem is listed at once. Labels and relationship types must be plain names,
so a mapping cannot inject Cypher.

---

## How graph_qa works

`graph_qa.py` (behind the MCP tool `ask_graph`, which the agent uses for data questions) first lets the LLM **pick the tool** (Step 11):

```
question ──LLM──┬── facts, numbers, counts      → Cypher         (route: "cypher")
                └── what customers SAY / FEEL   → vector search  (route: "vector")
```

| Question | Route | Why |
|---|---|---|
| Which supplier is the most unreliable? | cypher | exact facts from shipments |
| What is the average rating per category? | cypher | numbers |
| What do customers complain about regarding price? | vector | meaning: finds all **8** price complaints. Cypher's `CONTAINS 'price'` found only 5 and missed *"A bit expensive"* |
| Which products arrive damaged or not fresh? | vector | meaning |

The choice costs no extra LLM call: the LLM replies with either Cypher or
`SEARCH_REVIEWS: <phrase>`. The vector route keeps the reviews scoring within 0.06 of the
best match, because with this model even unrelated reviews score about 0.78.
This is a **workflow with routing** (the LLM picks 1 of 2 tools), not yet a full agent loop.

**The Cypher route:**

1. Read the live graph **schema** and the **business rules** from Neo4j.
2. Send them with the question to the Groq LLM, which writes a Cypher query.
3. Block any write keywords (`CREATE`, `DELETE`, `MERGE`, ...) and run it as a **read-only** transaction.
4. On an error, or 0 rows with warnings, send the error back to the LLM to fix (up to 2 retries).
5. The LLM turns the rows into a short plain-English answer.

The notebook `notebooks/llm_experiments.ipynb` shows why each step exists. Without
the schema, the LLM invented properties. Without the rules, "unreliable" was guessed.
Retries fixed syntax errors.

---

## Tests

```bash
.venv/Scripts/python.exe -m pytest -v
```

47 tests run **offline** in a few seconds. Fake Neo4j and fake LLM objects replace the
real services, so the tests need no keys and cost nothing. They check:

- **Safety**: `DELETE`, `CREATE`, `SET` and `MERGE` are blocked before they reach Neo4j, in any letter case.
  Property names like `createdAt` are still allowed.
- **The agent**: read tools run straight away, an action pauses for a human, runs on "approve",
  runs with the new quantity on "edit", and never runs on "reject" (the agent is told why).
  The reorder tool is a write, saves the human's decision, refuses bad input and never duplicates.
- **Routing**: a meaning question goes to vector search (and never runs Cypher), a fact question to Cypher,
  and only the strong matches are kept.
- **The retry loop**: a syntax error and a made-up label both get fixed on the 2nd attempt.
  After the maximum number of retries it gives up politely.
- **The API**: an unknown SKU returns 404, and `/inventory/at-risk` is not mistaken for a SKU.
  `POST /agent` answers a question in one call, and pauses a task that changes data;
  `/agent/decide` returns 404, 409, 400 or 422 for a wrong request.
- **Vector search**: one vector per review is stored, a 384-dimension cosine index is created,
  and the search uses the index and then follows the graph, read-only.
- **The MCP server**: it offers exactly 8 tools, queries run read-only, and an unknown concept
  returns the list of valid ones.
- **The generic loader**: the Cypher is generated in the right order with real types, an empty
  foreign key gives no arrow, a bad mapping lists every problem, and missing nodes are reported.

---

## Safety

- Secrets live only in `.env`, which is in `.gitignore`.
- TLS certificate checks stay on (the certifi trust store fixes Aura on Windows).
- LLM-written Cypher runs read-only and is capped at 20 rows.

## Next steps

- `suggest_mapping.py`: an LLM reads new CSV headers and drafts the YAML mapping for a human to review.
- More actions for the agent (for example, notify the supplier team), and a small web page for approvals on top of `/agent/decide`.
- Replace generated CSVs with real source systems.
