"""
test_api.py - tests for the FastAPI endpoints (src/api.py), fully offline.

FastAPI's TestClient calls the endpoints like a browser would, but in memory.
We do NOT use "with TestClient(...)", so the startup code (which connects to
Neo4j and Groq) never runs. Instead we put fakes into api.db ourselves.
"""

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage

import api
from conftest import FakeDriver
from src.agent import build_agent
from test_agent import REORDER, TOOLS, FakeLLM, FakeMCP, tool_call   # fake LLM + fake MCP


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


# ----------------------------------------------------------------------
# Step 13: ONE DOOR - POST /agent for questions and tasks,
# POST /agent/decide when the agent waits for a human.
# The agent uses the fake LLM and fake MCP from test_agent.py.
# ----------------------------------------------------------------------
def fake_agent(*replies):
    """Put an agent with planned LLM replies into the API; return its fake MCP."""
    mcp = FakeMCP()
    api.db["agent"] = build_agent(FakeLLM(*replies), mcp, TOOLS)
    api.db["threads"] = {}
    return mcp


def test_a_question_is_answered_in_one_call(client):
    mcp = fake_agent(tool_call("ask_graph", {"question": "Which suppliers are unreliable?"}),
                     AIMessage(content="GreenFarm Co is unreliable (33% on time)."))
    resp = client.post("/agent", json={"message": "Which suppliers are unreliable?"})
    body = resp.json()
    assert body["status"] == "done"                          # no human needed
    assert body["answer"] == "GreenFarm Co is unreliable (33% on time)."
    assert mcp.called == ["ask_graph"]


def test_a_task_that_changes_data_waits_for_the_human(client):
    mcp = fake_agent(tool_call("create_reorder_request", dict(REORDER)))
    body = client.post("/agent", json={"message": "reorder low stock"}).json()
    assert body["status"] == "waiting_for_human"
    assert body["pending_actions"][0]["args"]["sku"] == "P016"
    assert mcp.called == []                                   # nothing written yet


def test_decide_edit_then_done(client):
    mcp = fake_agent(tool_call("create_reorder_request", dict(REORDER)),
                     AIMessage(content="Created 1 request with 30 units."))
    thread_id = client.post("/agent", json={"message": "reorder"}).json()["thread_id"]

    resp = client.post("/agent/decide", json={"thread_id": thread_id,
                                              "decision": "edit", "qty": 30})
    assert resp.json()["status"] == "done"
    assert mcp.args[0]["qty"] == 30

    # Deciding again on a finished task -> 409 Conflict
    again = client.post("/agent/decide", json={"thread_id": thread_id, "decision": "approve"})
    assert again.status_code == 409


def test_decide_bad_requests(client):
    fake_agent(tool_call("create_reorder_request", dict(REORDER)))
    thread_id = client.post("/agent", json={"message": "reorder"}).json()["thread_id"]

    assert client.post("/agent/decide", json={"thread_id": "nope",
                                              "decision": "approve"}).status_code == 404
    assert client.post("/agent/decide", json={"thread_id": thread_id,
                                              "decision": "edit"}).status_code == 400   # no qty
    assert client.post("/agent/decide", json={"thread_id": thread_id,
                                              "decision": "maybe"}).status_code == 422  # not a choice


def test_agent_without_message_gives_422(client):
    fake_agent()
    assert client.post("/agent", json={}).status_code == 422  # pydantic rejects it
