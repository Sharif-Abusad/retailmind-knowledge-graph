"""
test_graph_qa.py - tests for the Text2Cypher workflow (src/graph_qa.py).

Run all tests:   .venv/Scripts/python.exe -m pytest -v
"""

import pytest
from neo4j.exceptions import CypherSyntaxError

import graph_qa
from conftest import FakeDriver


# ----------------------------------------------------------------------
# 1) clean_cypher: LLMs often wrap code in ``` fences
# ----------------------------------------------------------------------
def test_clean_cypher_removes_fences_and_semicolon():
    raw = "```cypher\nMATCH (n) RETURN n LIMIT 5;\n```"
    assert graph_qa.clean_cypher(raw) == "MATCH (n) RETURN n LIMIT 5"


def test_clean_cypher_leaves_plain_query_alone():
    assert graph_qa.clean_cypher("MATCH (n) RETURN n") == "MATCH (n) RETURN n"


# ----------------------------------------------------------------------
# 2) run_read_only: the safety lock
# ----------------------------------------------------------------------
@pytest.mark.parametrize("query", [
    "MATCH (n) DETACH DELETE n",
    "CREATE (:Product {sku: 'X'})",
    "MATCH (p:Product) SET p.price = 0",
    "merge (s:Store {name: 'Fake'})",          # lower case is blocked too
])
def test_write_queries_are_blocked(query):
    driver = FakeDriver()                      # has no planned results
    with pytest.raises(PermissionError):
        graph_qa.run_read_only(driver, query)
    assert driver.queries == []                # the query never reached Neo4j


def test_read_query_returns_rows_capped_at_max_rows():
    driver = FakeDriver([{"i": i} for i in range(50)])
    rows, warnings = graph_qa.run_read_only(driver, "MATCH (n) RETURN n")
    assert len(rows) == graph_qa.MAX_ROWS      # 50 rows in, 20 out
    assert warnings == []


def test_property_names_containing_write_words_are_allowed():
    # "createdAt" / "offset" contain CREATE / SET but are not keywords
    driver = FakeDriver([{"d": "2026-11-01"}])
    rows, _ = graph_qa.run_read_only(driver, "MATCH (o:Order) RETURN o.createdAt, o.offset AS d")
    assert rows == [{"d": "2026-11-01"}]


# ----------------------------------------------------------------------
# 3) GraphQA.answer: the retry loop
# ----------------------------------------------------------------------
def make_qa(driver, llm_replies, monkeypatch):
    """Build a GraphQA without connecting anywhere; the LLM gives planned replies."""
    replies = list(llm_replies)
    monkeypatch.setattr(graph_qa, "ask_llm", lambda llm, system, user: replies.pop(0))
    qa = object.__new__(graph_qa.GraphQA)      # skip __init__ (no real connections)
    qa.driver, qa.llm, qa.system = driver, None, "test schema"
    return qa


def test_answer_works_first_time(monkeypatch):
    driver = FakeDriver([{"supplier": "GreenFarm Co", "onTimeRate": 0.33}])
    qa = make_qa(driver, ["MATCH (s:Supplier) RETURN s", "GreenFarm Co is unreliable."],
                 monkeypatch)
    result = qa.answer("Which suppliers are unreliable?")
    assert result["attempts"] == 1
    assert result["rows"] == [{"supplier": "GreenFarm Co", "onTimeRate": 0.33}]
    assert result["answer"] == "GreenFarm Co is unreliable."


def test_answer_fixes_a_syntax_error(monkeypatch):
    driver = FakeDriver(CypherSyntaxError("Invalid input"), [{"n": 1}])
    qa = make_qa(driver, ["MATCH (n RETURN n",      # broken query
                          "MATCH (n) RETURN n",     # the LLM's fix
                          "There is 1 result."],
                 monkeypatch)
    result = qa.answer("anything")
    assert result["attempts"] == 2
    assert result["cypher"] == "MATCH (n) RETURN n"
    assert result["rows"] == [{"n": 1}]


def test_answer_fixes_wrong_label_warning(monkeypatch):
    # 0 rows + "label does not exist" warning = the LLM invented a name
    driver = FakeDriver(([], ["The label `Item` does not exist"]), [{"sku": "P017"}])
    qa = make_qa(driver, ["MATCH (i:Item) RETURN i.sku AS sku",
                          "MATCH (p:Product) RETURN p.sku AS sku",
                          "Product P017."],
                 monkeypatch)
    result = qa.answer("List products")
    assert result["attempts"] == 2
    assert result["rows"] == [{"sku": "P017"}]


def test_answer_gives_up_after_max_fixes(monkeypatch):
    errors = [CypherSyntaxError("bad") for _ in range(graph_qa.MAX_FIXES + 1)]
    driver = FakeDriver(*errors)
    qa = make_qa(driver, ["BAD"] * (graph_qa.MAX_FIXES + 1), monkeypatch)
    result = qa.answer("anything")
    assert result["attempts"] == graph_qa.MAX_FIXES + 1
    assert result["answer"].startswith("Sorry")


def test_answer_refuses_llm_written_delete(monkeypatch):
    driver = FakeDriver()
    qa = make_qa(driver, ["MATCH (n) DETACH DELETE n"], monkeypatch)
    result = qa.answer("delete everything")
    assert "Blocked" in result["answer"]
    assert driver.queries == []


# ----------------------------------------------------------------------
# 4) Step 11: the LLM picks the tool (Cypher or vector search)
# ----------------------------------------------------------------------
def review(text, similarity):
    return {"review": text, "similarity": similarity, "product": "Almond Butter"}


def test_keep_strong_matches_keeps_only_those_close_to_the_best():
    rows = [review("Too pricey", 0.87), review("A bit expensive", 0.85),
            review("Great value", 0.80)]          # 0.07 below the best -> dropped
    kept = graph_qa.keep_strong_matches(rows)
    assert [r["review"] for r in kept] == ["Too pricey", "A bit expensive"]
    assert graph_qa.keep_strong_matches([]) == []


def test_meaning_question_goes_to_vector_search(monkeypatch):
    searched = []
    def fake_search(driver, text, k):
        searched.append(text)
        return [review("Too pricey", 0.87), review("Arrived damaged", 0.70)]
    monkeypatch.setattr(graph_qa.vector_search, "search", fake_search)

    driver = FakeDriver()                         # Cypher must never be run
    qa = make_qa(driver, ["SEARCH_REVIEWS: complaints about price",
                          "Customers find it too pricey."], monkeypatch)
    result = qa.answer("What do customers say about price?")
    assert result["route"] == "vector"
    assert searched == ["complaints about price"]  # the LLM's phrase was searched
    assert [r["review"] for r in result["rows"]] == ["Too pricey"]
    assert result["answer"] == "Customers find it too pricey."
    assert driver.queries == []


def test_fact_question_still_uses_cypher(monkeypatch):
    driver = FakeDriver([{"n": 50}])
    qa = make_qa(driver, ["MATCH (p:Product) RETURN count(p) AS n", "There are 50."],
                 monkeypatch)
    result = qa.answer("How many products are there?")
    assert result["route"] == "cypher"
    assert driver.routing == ["r"]                # still read-only
