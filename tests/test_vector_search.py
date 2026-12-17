"""
test_vector_search.py - tests for Step 9 (src/vector_search.py), fully offline.

The real embedding model is replaced by a tiny fake that returns fixed numbers,
and Neo4j is replaced by FakeDriver. So we test OUR logic: what is stored,
which index is created, and what the search query sends and returns.
"""

import pytest

from conftest import FakeDriver
from src import vector_search


@pytest.fixture(autouse=True)
def fake_embeddings(monkeypatch):
    """Every text becomes [length of text, 1.0] - no model download needed."""
    monkeypatch.setattr(vector_search, "embed",
                        lambda texts: [[float(len(t)), 1.0] for t in texts])


def test_build_stores_one_vector_per_review_and_creates_the_index():
    driver = FakeDriver(
        [{"id": "R0001", "text": "Too pricey"}, {"id": "R0002", "text": "Great"}],  # read reviews
        [],    # SET r.embedding
        [],    # CREATE VECTOR INDEX
        [],    # db.awaitIndexes
    )
    count = vector_search.build(driver)
    assert count == 2
    assert "SET r.embedding" in driver.queries[1]
    assert "CREATE VECTOR INDEX review_embeddings IF NOT EXISTS" in driver.queries[2]
    assert "`vector.dimensions`: 384" in driver.queries[2]
    assert "'cosine'" in driver.queries[2]


def test_search_uses_the_vector_index_then_follows_the_graph():
    driver = FakeDriver([{"review": "Overpriced compared to other brands.",
                          "similarity": 0.82, "product": "Premium Almond Butter",
                          "supplier": "NutriPlant Foods"}])
    rows = vector_search.search(driver, "too expensive", k=3)
    query = driver.queries[0]
    assert "db.index.vector.queryNodes('review_embeddings'" in query   # RAG part
    assert "[:ABOUT]->(product:Product)" in query                       # Graph part
    assert "[:SUPPLIED_BY]->(supplier:Supplier)" in query
    assert driver.routing == ["r"]                                      # read-only
    assert rows[0]["product"] == "Premium Almond Butter"
