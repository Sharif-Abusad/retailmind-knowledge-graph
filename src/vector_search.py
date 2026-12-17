"""
vector_search.py - Step 9: search reviews by MEANING, then follow the graph (GraphRAG).

THE PROBLEM
    Cypher finds EXACT words. Ask for reviews about "price" and it misses
    "Too pricey", "Overpriced" and "Expensive for what you get" - different
    words, same meaning.

THE IDEA: EMBEDDINGS
    An embedding model turns a text into a list of numbers (here 384 numbers)
    that captures its MEANING. Texts with similar meaning get similar numbers:

        "Too pricey"         -> [0.12, -0.08, 0.33, ...]  \
        "Overpriced"         -> [0.11, -0.07, 0.31, ...]   >  close together
        "Way too expensive"  -> [0.13, -0.09, 0.30, ...]  /
        "Great quality"      -> [-0.40, 0.25, 0.02, ...]     far away

    "Close" is measured with COSINE SIMILARITY: 1.0 = same meaning, lower = less alike.

THE 3 STEPS IN THIS FILE
    1. EMBED  : turn every review text into numbers, store them on the Review node
    2. INDEX  : create a Neo4j VECTOR INDEX, so Neo4j can find the closest ones fast
    3. SEARCH : find reviews closest in meaning to a question (the "RAG" part),
                then FOLLOW THE GRAPH from each review to its product, category,
                supplier and customer (the "Graph" part)  ->  GraphRAG

    No separate vector database is needed: Neo4j stores the numbers itself.
    The embedding model runs on your computer: free, no API key.

Run (from the project folder):
    .venv/Scripts/python.exe -m src.vector_search                  (build + demo)
    .venv/Scripts/python.exe -m src.vector_search "too expensive"  (search only)
Re-run the build after load_graph.py --reset (a reset deletes the embeddings).
"""

import logging
import os
import sys

from src.config import PROJECT_ROOT, get_neo4j_driver

# Neo4j logs a notice that db.index.vector.queryNodes has a newer replacement
# (the SEARCH clause). It still works fine, so we only show real errors.
logging.getLogger("neo4j").setLevel(logging.ERROR)

INDEX_NAME = "review_embeddings"
MODEL_NAME = "BAAI/bge-small-en-v1.5"   # small, fast, good English model
DIMENSIONS = 384                         # how many numbers this model makes per text


# ----------------------------------------------------------------------
# 1) EMBED: text -> numbers
# ----------------------------------------------------------------------
_model = None   # the model is loaded once, on first use (loading takes a few seconds)


def embed(texts):
    """Turn a list of texts into a list of embeddings (each = a list of 384 floats)."""
    global _model
    if _model is None:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # quiet a Windows warning
        from fastembed import TextEmbedding
        # The model files (~70 MB) download once into the project's .models folder
        _model = TextEmbedding(MODEL_NAME, cache_dir=str(PROJECT_ROOT / ".models"))
    return [vector.tolist() for vector in _model.embed(texts)]


# ----------------------------------------------------------------------
# 2) BUILD: store the numbers on each Review + create the vector index
# ----------------------------------------------------------------------
def build(driver):
    """Embed every review text and create the vector index. Safe to run again."""
    records, _, _ = driver.execute_query(
        "MATCH (r:Review) RETURN r.reviewId AS id, r.text AS text ORDER BY id")
    ids = [r["id"] for r in records]
    vectors = embed([r["text"] for r in records])

    # Save each review's numbers on its node, all in one call (UNWIND, as in Step 3)
    driver.execute_query("""
        UNWIND $rows AS row
        MATCH (r:Review {reviewId: row.id})
        SET r.embedding = row.vector
    """, rows=[{"id": i, "vector": v} for i, v in zip(ids, vectors)])

    # The vector index: like a normal index, but for "which numbers are closest?"
    driver.execute_query(f"""
        CREATE VECTOR INDEX {INDEX_NAME} IF NOT EXISTS
        FOR (r:Review) ON r.embedding
        OPTIONS {{indexConfig: {{
            `vector.dimensions`: {DIMENSIONS},
            `vector.similarity_function`: 'cosine'
        }}}}
    """)
    # A new index fills in the background; wait until it is ready to use
    driver.execute_query("CALL db.awaitIndexes(300)")
    return len(ids)


# ----------------------------------------------------------------------
# 3) SEARCH: closest reviews by meaning, then follow the graph
# ----------------------------------------------------------------------
SEARCH_QUERY = f"""
// Part 1 - VECTOR SEARCH (the "RAG" part): the k reviews closest in meaning
CALL db.index.vector.queryNodes('{INDEX_NAME}', $k, $vector)
YIELD node AS review, score

// Part 2 - GRAPH (the "Graph" part): follow the arrows from each review
MATCH (customer:Customer)-[:WROTE]->(review)-[:ABOUT]->(product:Product)
MATCH (product)-[:IN_CATEGORY]->(category:Category)
MATCH (product)-[:SUPPLIED_BY]->(supplier:Supplier)

RETURN review.text     AS review,
       review.rating   AS rating,
       round(score, 3) AS similarity,
       product.name    AS product,
       category.name   AS category,
       supplier.name   AS supplier,
       customer.name   AS customer
ORDER BY similarity DESC
"""


def search(driver, text, k=5):
    """Find the k reviews whose MEANING is closest to `text`, with their graph context."""
    vector = embed([text])[0]
    records, _, _ = driver.execute_query(SEARCH_QUERY, k=k, vector=vector, routing_="r")
    return [r.data() for r in records]


# ----------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------
def show(driver, text):
    print(f'\nSearch: "{text}"')
    for row in search(driver, text):
        print(f"  {row['similarity']:.3f}  {row['rating']}*  {row['review']:<45} "
              f"-> {row['product']} ({row['category']}, supplier {row['supplier']})")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    driver = get_neo4j_driver()
    if len(sys.argv) > 1:                      # search only
        show(driver, " ".join(sys.argv[1:]))
    else:                                      # build, then demo
        print(f"Embedded {build(driver)} reviews and created the '{INDEX_NAME}' index.")
        # None of these words appear in the reviews - the match is by MEANING
        show(driver, "customers complaining about the cost")
        show(driver, "product arrived spoiled or broken")
    driver.close()


if __name__ == "__main__":
    main()
