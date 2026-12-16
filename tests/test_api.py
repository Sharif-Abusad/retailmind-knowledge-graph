"""
test_api.py - tests for the FastAPI endpoints (src/api.py), fully offline.

FastAPI's TestClient calls the endpoints like a browser would, but in memory.
We do NOT use "with TestClient(...)", so the startup code (which connects to
Neo4j and Groq) never runs. Instead we put fakes into api.db ourselves.
"""

import pytest
from fastapi.testclient import TestClient

import api
from conftest import FakeDriver


class FakeQA:
    """Stands in for GraphQA: echoes the question back."""
    def answer(self, question):
        return {"question": question, "cypher": "MATCH (n) RETURN n",
                "rows": [], "answer": "fake answer", "attempts": 1}


@pytest.fixture
def client():
    api.db.clear()
    yield TestClient(api.app)
    api.db.clear()


def test_inventory_for_known_sku(client):
    api.db["driver"] = FakeDriver([{"product": "Oat Milk", "store": "Eastwood", "stock": 4,
                                    "reorderLevel": 25, "belowReorder": True}])
    resp = client.get("/inventory/P017")
    assert resp.status_code == 200
    assert resp.json()[0]["product"] == "Oat Milk"


def test_inventory_unknown_sku_gives_404(client):
    api.db["driver"] = FakeDriver([])          # no rows = unknown product
    resp = client.get("/inventory/NOPE")
    assert resp.status_code == 404


def test_at_risk_route_is_not_mistaken_for_a_sku(client):
    # "/inventory/at-risk" must hit its own endpoint, not "/inventory/{sku}"
    driver = FakeDriver([{"product": "Spinach"}])
    api.db["driver"] = driver
    resp = client.get("/inventory/at-risk")
    assert resp.status_code == 200
    assert "BR-SUPPLIER-RELIABILITY" in driver.queries[0]


def test_ask_returns_the_answer(client):
    api.db["qa"] = FakeQA()
    resp = client.post("/ask", json={"question": "Which suppliers are unreliable?"})
    assert resp.status_code == 200
    assert resp.json()["question"] == "Which suppliers are unreliable?"


def test_ask_without_question_gives_422(client):
    api.db["qa"] = FakeQA()
    resp = client.post("/ask", json={})
    assert resp.status_code == 422             # pydantic rejects it automatically


def test_ask_with_line_break_in_json_gives_422(client):
    # The exact error from the demo: a raw line break inside a JSON string
    api.db["qa"] = FakeQA()
    resp = client.post("/ask", content=b'{"question": "line one\nline two"}',
                       headers={"Content-Type": "application/json"})
    assert resp.status_code == 422
