"""
test_mcp_server.py - tests for the MCP server (src/mcp_server.py), fully offline.

The MCP SDK can connect a client to a server IN MEMORY (no subprocess, no stdio):
    async with Client(server) as client: ...
So we test the real MCP conversation - list the tools, call them - while the
server uses our FakeDriver instead of Neo4j.
"""

import asyncio
import json

import pytest
from mcp import Client

from conftest import FakeDriver
from src import mcp_server


@pytest.fixture(autouse=True)
def clean_connections():
    """Every test starts with no connections (so no real Neo4j is ever opened)."""
    mcp_server.connections.clear()
    yield
    mcp_server.connections.clear()


def call(tool, arguments=None):
    """Connect an MCP client in memory, call one tool, return its parsed result."""
    async def run():
        async with Client(mcp_server.server) as client:
            result = await client.call_tool(tool, arguments or {})
            # The agent receives the tool's return value as text blocks:
            # a dict comes as ONE block of JSON, a list as one block per item
            texts = [block.text for block in result.content]
            return json.loads(texts[0]) if texts[0].startswith("{") else texts
    return asyncio.run(run())


def test_server_offers_all_tools():
    async def run():
        async with Client(mcp_server.server) as client:
            return [t.name for t in (await client.list_tools()).tools]
    assert sorted(asyncio.run(run())) == ["ask_graph", "create_reorder_request",
                                          "find_stock_risks", "get_business_rules",
                                          "get_context", "list_concepts",
                                          "list_reorder_requests", "search_reviews"]


def test_get_context_returns_the_row():
    mcp_server.connections["driver"] = FakeDriver(
        [{"concept": "Inventory", "tables": ["stock_levels"], "teams": ["Supply Chain Tech"]}])
    result = call("get_context", {"concept": "Inventory"})
    assert result["tables"] == ["stock_levels"]
    assert result["teams"] == ["Supply Chain Tech"]


def test_get_context_unknown_concept_lists_valid_ones():
    # 1st query: the concept is not found -> 2nd query: list_concepts
    mcp_server.connections["driver"] = FakeDriver([], [{"name": "Inventory"}, {"name": "Order"}])
    result = call("get_context", {"concept": "Banana"})
    assert "Unknown concept" in result["error"]
    assert result["validConcepts"] == ["Inventory", "Order"]


def test_queries_run_read_only():
    driver = FakeDriver([{"name": "Inventory"}])
    mcp_server.connections["driver"] = driver
    assert call("list_concepts") == ["Inventory"]
    assert "BusinessConcept" in driver.queries[0]
    assert driver.routing == ["r"]                # "r" = read transaction


def test_ask_graph_uses_graph_qa():
    class FakeQA:
        def answer(self, question):
            return {"question": question, "answer": "GreenFarm Co"}
    mcp_server.connections["qa"] = FakeQA()
    result = call("ask_graph", {"question": "Which suppliers are unreliable?"})
    assert result["answer"] == "GreenFarm Co"
    assert json.dumps(result)                     # the result is valid JSON for the agent


# ----------------------------------------------------------------------
# Step 12: the ACTION tool create_reorder_request
# ----------------------------------------------------------------------
def test_reorder_request_is_created_as_a_write():
    driver = FakeDriver([{"requestId": "S02-P016", "qty": 34, "status": "pending", "isNew": True}])
    mcp_server.connections["driver"] = driver
    result = call("create_reorder_request",
                  {"store_id": "S02", "sku": "P016", "qty": 34, "reason": "stock risk"})
    assert result["message"] == "Reorder request created."
    assert "MERGE (r:ReorderRequest" in driver.queries[0]
    assert driver.routing == [None]          # a WRITE, not a read-only query


def test_reorder_request_saves_the_human_decision():
    # Step 13: who approved it, and the agent's original qty when a human edited it
    driver = FakeDriver([{"requestId": "S02-P016", "qty": 30, "status": "pending", "isNew": True}])
    mcp_server.connections["driver"] = driver
    call("create_reorder_request", {"store_id": "S02", "sku": "P016", "qty": 30,
                                    "reason": "risk", "approved_by": "Sir", "edited_from": 34})
    assert driver.params[0]["approvedBy"] == "Sir"
    assert driver.params[0]["editedFrom"] == 34


def test_reorder_request_twice_creates_nothing_new():
    driver = FakeDriver([{"requestId": "S02-P016", "qty": 34, "status": "pending", "isNew": False}])
    mcp_server.connections["driver"] = driver
    result = call("create_reorder_request",
                  {"store_id": "S02", "sku": "P016", "qty": 34, "reason": "again"})
    assert "already exists" in result["message"]


def test_reorder_request_rejects_bad_input():
    driver = FakeDriver([])                  # the store does not stock this product
    mcp_server.connections["driver"] = driver
    assert "does not stock" in call("create_reorder_request",
        {"store_id": "S99", "sku": "P016", "qty": 5, "reason": "x"})["error"]
    assert "more than 0" in call("create_reorder_request",
        {"store_id": "S02", "sku": "P016", "qty": 0, "reason": "x"})["error"]
