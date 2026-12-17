"""
graph_qa.py - Steps 6 + 11: ask the knowledge graph questions in plain English.

This is the clean version of what worked in notebooks/llm_experiments.ipynb.

STEP 11: THE LLM PICKS THE RIGHT TOOL (routing)
    Some questions are about FACTS, others about what customers SAY:

        "Which supplier is the most unreliable?"     -> facts    -> Cypher
        "What do customers complain about on price?"  -> meaning  -> vector search

    Cypher matches exact words: CONTAINS 'price' misses "A bit expensive".
    Vector search (Step 9) matches meaning, so it finds those too.
    The LLM decides: it replies with Cypher, OR with
    "SEARCH_REVIEWS: <phrase>". No extra LLM call is needed for that choice.

    Honest name: this is a workflow WITH ROUTING (the LLM picks 1 of 2 tools).
    A full agent would loop: pick a tool, look at the result, pick again...

ROUTE 1 - CYPHER (Text2Cypher, Step 6)
    1. Read the SCHEMA and BUSINESS RULES from the graph   (context for the LLM)
    2. LLM writes a Cypher query for the question
    3. Run it READ-ONLY on Neo4j
    4. If it fails (or uses names that don't exist) -> send the problem back,
       LLM fixes the query (max 2 fixes)
    5. LLM explains the rows in plain English (only using those rows)

ROUTE 2 - VECTOR (GraphRAG, Step 9)
    1. Search reviews by meaning, each with its product, category, supplier, customer
    2. Keep only the strong matches (close to the best one)
    3. LLM explains those rows in plain English

Run (from the project folder):
    python -m src.graph_qa "Which suppliers are unreliable?"
    python -m src.graph_qa                    (interactive: type questions, 'exit' to stop)

Free-tier friendly: about 2 Groq calls per question (3-4 if a fix is needed).
"""

import json
import logging
import re
import sys

from neo4j.exceptions import Neo4jError

from src import vector_search
from src.config import LLM_MODEL, get_llm_client, get_neo4j_driver

# Neo4j prints warnings (e.g. "property does not exist") to the console.
# We read those warnings ourselves (see run_read_only), so hide the noisy log.
logging.getLogger("neo4j").setLevel(logging.ERROR)

MAX_FIXES = 2          # how many times the LLM may repair a failed query
MAX_ROWS = 20          # keep results small (readable + fewer tokens)

# Route 2 (vector search): how the LLM asks for it, and which results to keep.
SEARCH_WORD = "SEARCH_REVIEWS:"
SEARCH_K = 15          # look at the 15 closest reviews...
KEEP_WITHIN = 0.06     # ...and keep those almost as close as the best one.
# Why not a fixed cutoff like 0.8? With this model even unrelated reviews
# score about 0.78, so "close to the BEST match" separates them better.

# Words that CHANGE data. GraphQA is only allowed to READ.
WRITE_WORDS = r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|LOAD\s+CSV)\b"


# ----------------------------------------------------------------------
# 1) Context from the graph: schema + business rules
# ----------------------------------------------------------------------
def get_schema(driver):
    """Describe the graph in text: node labels, properties, relationships."""
    nodes, _, _ = driver.execute_query("""
        CALL db.schema.nodeTypeProperties() YIELD nodeLabels, propertyName
        // hide "embedding" (Step 9): 384 numbers the LLM should never return
        WITH nodeLabels, propertyName WHERE propertyName <> 'embedding'
        RETURN nodeLabels[0] AS label, collect(propertyName) AS props ORDER BY label""")
    rels, _, _ = driver.execute_query("""
        MATCH (a)-[r]->(b)
        RETURN DISTINCT labels(a)[0] AS a, type(r) AS t, labels(b)[0] AS b, keys(r) AS props""")

    lines = ["Nodes (label: properties):"]
    lines += [f"  (:{n['label']}) {', '.join(n['props'])}" for n in nodes]
    lines.append("Relationships:")
    for r in rels:
        props = f" {{{', '.join(r['props'])}}}" if r["props"] else ""
        lines.append(f"  (:{r['a']})-[:{r['t']}{props}]->(:{r['b']})")
    return "\n".join(lines)


def get_business_rules(driver):
    """Business meaning stored in the graph (experiment 3 showed we need it)."""
    records, _, _ = driver.execute_query(
        "MATCH (b:BusinessRule) RETURN b.ruleId AS id, b.description AS rule, "
        "b.threshold AS threshold ORDER BY id")
    lines = [f"- {r['id']}: {r['rule']} (threshold = {r['threshold']})" for r in records]
    lines.append("- A shipment is on time when delayDays = 0.")
    return "\n".join(lines)


def build_system_prompt(schema, rules):
    """The instructions the LLM sees before every question."""
    return f"""You write Neo4j Cypher queries for RetailMind, a retail knowledge graph.
Use ONLY the labels, relationships and properties in this schema:
{schema}

Business rules (use these definitions):
{rules}

Choosing a tool:
- If the question is about what customers SAY or FEEL in their reviews
  (complaints, opinions, praise, problems they describe), do NOT write Cypher.
  Reply with exactly one line:  {SEARCH_WORD} <short phrase of the meaning to search for>
  Example: {SEARCH_WORD} complaints that the price is too high
- For everything else (numbers, counts, average ratings, stock, orders,
  suppliers, shipments, software), write a Cypher query.

Hints:
- Stock lives on the relationship (:Store)-[:STOCKS {{qty, reorderLevel}}]->(:Product).
- Questions about building software (tables, services, APIs, teams) use the
  BusinessConcept, Table, Service, API, Team and BusinessRule nodes.

Rules: read-only queries only. Return at most {MAX_ROWS} rows.
Give returned columns short readable names (AS ...).
Reply with ONLY the Cypher query (or the {SEARCH_WORD} line), nothing else."""


# ----------------------------------------------------------------------
# 2) Small helpers: call the LLM, clean its output, run a query safely
# ----------------------------------------------------------------------
def ask_llm(llm, system, user):
    """Send ONE message to the LLM and return its text answer."""
    resp = llm.chat.completions.create(
        model=LLM_MODEL,
        messages=[{"role": "system", "content": system},
                  {"role": "user", "content": user}],
        temperature=0,           # same question -> (almost) same answer
        reasoning_effort="low",  # gpt-oss thinks less = faster + fewer tokens
    )
    return resp.choices[0].message.content.strip()


def clean_cypher(text):
    """Remove ```cypher ... ``` fences and a trailing semicolon."""
    text = re.sub(r"```(?:cypher)?", "", text)
    return text.strip().rstrip(";")


def run_read_only(driver, cypher):
    """
    Run a query that may only READ. Two safety locks:
      1. refuse queries containing write keywords
      2. run it in a READ transaction (Neo4j itself refuses writes)
    Returns (rows, warnings). Warnings are Neo4j's "this name does not exist" hints.
    """
    if re.search(WRITE_WORDS, cypher, re.IGNORECASE):
        raise PermissionError("Blocked: the query tries to change data.")

    records, summary, _ = driver.execute_query(cypher, routing_="r")
    rows = [r.data() for r in records[:MAX_ROWS]]
    # GQL status codes starting with "01" are warnings
    warnings = [g.status_description for g in summary.gql_status_objects
                if g.gql_status.startswith("01")]
    return rows, warnings


# ----------------------------------------------------------------------
# 3) GraphQA: the question-answering workflow
# ----------------------------------------------------------------------
class GraphQA:
    def __init__(self):
        self.driver = get_neo4j_driver()
        self.llm = get_llm_client()
        # Read the context ONCE at start-up
        self.system = build_system_prompt(get_schema(self.driver),
                                          get_business_rules(self.driver))

    def close(self):
        self.driver.close()

    def answer(self, question):
        """Question in English -> dict with route, cypher/search, rows, answer, attempts."""
        reply = ask_llm(self.llm, self.system, question)

        # Step 11: did the LLM choose vector search instead of Cypher?
        if reply.strip().upper().startswith(SEARCH_WORD):
            phrase = reply.strip()[len(SEARCH_WORD):].strip() or question
            return self.answer_by_meaning(question, phrase)

        cypher = clean_cypher(reply)
        rows, problem = [], None

        # Try the query; if something is wrong, let the LLM fix it (max MAX_FIXES)
        for attempt in range(1, MAX_FIXES + 2):
            try:
                rows, warnings = run_read_only(self.driver, cypher)
                # 0 rows + "does not exist" warnings = the LLM used wrong names
                problem = ("Query returned 0 rows. Neo4j warnings: " + " | ".join(warnings)
                           if not rows and warnings else None)
            except PermissionError as e:
                return {"question": question, "route": "cypher", "cypher": cypher,
                        "rows": [], "answer": str(e), "attempts": attempt}
            except Neo4jError as e:
                problem = f"Neo4j error: {e.message}"

            if problem is None or attempt > MAX_FIXES:
                break
            # stderr, not stdout: the MCP server (Step 8) uses stdout for its messages
            print(f"  attempt {attempt} had a problem -> asking the LLM to fix it",
                  file=sys.stderr)
            cypher = clean_cypher(ask_llm(self.llm, self.system,
                f"Question: {question}\nThis Cypher query had a problem:\n{cypher}\n"
                f"Problem: {problem[:500]}\nReturn a corrected query."))

        if problem:
            text = f"Sorry, I could not build a working query. Last problem: {problem}"
        elif not rows:
            text = "The query ran fine but found no matching data."
        else:
            text = self.explain(question, cypher, rows)

        return {"question": question, "route": "cypher", "cypher": cypher, "rows": rows,
                "answer": text, "attempts": attempt}

    def answer_by_meaning(self, question, phrase):
        """Route 2: find reviews by MEANING (vector search), then explain them."""
        found = vector_search.search(self.driver, phrase, k=SEARCH_K)
        rows = keep_strong_matches(found)[:MAX_ROWS]
        text = (self.explain(question, f"vector search for: {phrase}", rows) if rows
                else "No reviews match that meaning.")
        return {"question": question, "route": "vector", "search": phrase, "cypher": None,
                "rows": rows, "answer": text, "attempts": 1}

    def explain(self, question, how, rows):
        """Turn rows into 2-4 plain sentences, using ONLY those rows.
        `how` = the Cypher query, or the vector search phrase, that found the rows."""
        data = json.dumps(rows, default=str)[:3000]   # cap size for the free tier
        return ask_llm(self.llm,
            "You explain knowledge graph results to business users. "
            "Use only the given rows; never invent facts.",
            f"Question: {question}\nHow the rows were found:\n{how}\nRows (JSON): {data}\n\n"
            "Answer in 2-4 simple sentences.")


def keep_strong_matches(rows):
    """Keep reviews whose similarity is within KEEP_WITHIN of the best match."""
    if not rows:
        return []
    best = max(r["similarity"] for r in rows)
    return [r for r in rows if r["similarity"] >= best - KEEP_WITHIN]


# ----------------------------------------------------------------------
# 4) Command line
# ----------------------------------------------------------------------
def show(result):
    print(f"\nQ: {result['question']}")
    if result["route"] == "vector":
        print(f"\nRoute: VECTOR search for \"{result['search']}\"")
    else:
        print(f"\nRoute: CYPHER (attempts: {result['attempts']}):\n{result['cypher']}")
    print(f"\nRows ({len(result['rows'])}):")
    for r in result["rows"][:10]:
        print("  ", r)
    print(f"\nAnswer:\n{result['answer']}\n")
    print("-" * 70)


def main():
    # LLM answers can contain special characters; Windows consoles need UTF-8
    sys.stdout.reconfigure(encoding="utf-8")
    qa = GraphQA()
    try:
        if len(sys.argv) > 1:                       # one question from the command line
            show(qa.answer(" ".join(sys.argv[1:])))
        else:                                       # interactive mode
            print("Ask RetailMind a question (type 'exit' to stop).")
            while (q := input("\n> ").strip()).lower() not in ("exit", "quit", ""):
                show(qa.answer(q))
    finally:
        qa.close()


if __name__ == "__main__":
    main()
