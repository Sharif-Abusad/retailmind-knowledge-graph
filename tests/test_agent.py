"""
test_agent.py - tests for the LangGraph agent (Steps 12 + 13, src/agent.py).

Offline: a FAKE LLM gives planned decisions, and a FAKE MCP client records
which tools were called. So we test the FLOWCHART itself:
read tools run straight away, action tools wait for a HUMAN decision
(approve, edit the quantity, or reject with a reason).
"""

import asyncio
from types import SimpleNamespace

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from src import agent as agent_module


class FakeLLM:
    """Returns the planned replies one by one, like an LLM making decisions."""
    def __init__(self, *replies):
        self.replies = list(replies)

    def bind_tools(self, tools):
        self.tools = tools
        return self

    async def ainvoke(self, messages):
        return self.replies.pop(0)


class FakeMCP:
    """Records tool calls (names and arguments); every tool answers with a short text."""
    def __init__(self):
        self.called = []
        self.args = []

    async def call_tool(self, name, args):
        self.called.append(name)
        self.args.append(args)
        return SimpleNamespace(content=[SimpleNamespace(text=f"{name} done")])


def tool_call(name, args=None, call_id="1"):
    """An LLM reply that asks for one tool."""
    return AIMessage(content="", tool_calls=[{"name": name, "args": args or {}, "id": call_id}])


REORDER = {"store_id": "S02", "sku": "P016", "qty": 34, "reason": "stock risk"}
TOOLS = [SimpleNamespace(name="find_stock_risks", description="read", input_schema={}),
         SimpleNamespace(name="create_reorder_request", description="action", input_schema={})]
CONFIG = {"configurable": {"thread_id": "test"}}


def start(llm, mcp, task="reorder"):
    """Build the agent and run it until it finishes or pauses for a human."""
    agent = agent_module.build_agent(llm, mcp, TOOLS)
    asyncio.run(agent.ainvoke({"messages": [HumanMessage(task)]}, CONFIG))
    return agent


def decide(agent, **decision):
    """Resume a paused agent with a human decision."""
    asyncio.run(agent.ainvoke(Command(resume=decision), CONFIG))


def paused_actions(agent):
    interrupts = asyncio.run(agent.aget_state(CONFIG)).interrupts
    return interrupts[0].value if interrupts else None


def test_mcp_tools_are_given_to_the_llm_in_function_format():
    llm = FakeLLM(AIMessage(content="done"))
    agent_module.build_agent(llm, FakeMCP(), TOOLS)
    assert [t["function"]["name"] for t in llm.tools] == ["find_stock_risks",
                                                          "create_reorder_request"]


def test_read_tool_runs_without_asking():
    llm = FakeLLM(tool_call("find_stock_risks"), AIMessage(content="2 risks found."))
    mcp = FakeMCP()
    agent = start(llm, mcp)
    assert mcp.called == ["find_stock_risks"]          # ran straight away
    assert paused_actions(agent) is None               # never asked the human


def test_action_waits_for_the_human_then_runs_on_approve():
    llm = FakeLLM(tool_call("create_reorder_request", dict(REORDER)),
                  AIMessage(content="Reorder created."))
    mcp = FakeMCP()
    agent = start(llm, mcp)
    assert mcp.called == []                             # paused BEFORE running
    assert paused_actions(agent)[0]["tool"] == "create_reorder_request"

    decide(agent, decision="approve", reviewer="Sir")
    assert mcp.called == ["create_reorder_request"]     # ran after "approve"
    assert mcp.args[0]["qty"] == 34                     # as planned
    assert mcp.args[0]["approved_by"] == "Sir"          # audit trail


def test_edit_changes_the_quantity_before_running():
    llm = FakeLLM(tool_call("create_reorder_request", dict(REORDER)),
                  AIMessage(content="Reorder created with 30."))
    mcp = FakeMCP()
    agent = start(llm, mcp)
    decide(agent, decision="edit", qty=30)

    assert mcp.args[0]["qty"] == 30                     # the human's number
    assert mcp.args[0]["edited_from"] == 34             # the agent's number, kept
    # The LLM is told clearly that the human changed it, and that it is final
    result = [m for m in asyncio.run(agent.aget_state(CONFIG)).values["messages"]
              if m.type == "tool"][0].content
    assert "changed qty from 34 to 30" in result and "final" in result
    # The edited call REPLACED the original one in the memory (same message id)
    messages = asyncio.run(agent.aget_state(CONFIG)).values["messages"]
    assert [m.tool_calls[0]["args"]["qty"] for m in messages if getattr(m, "tool_calls", None)] == [30]


def test_reject_runs_nothing_and_tells_the_agent_why():
    llm = FakeLLM(tool_call("create_reorder_request", dict(REORDER)),
                  AIMessage(content="OK, I did not reorder."))
    mcp = FakeMCP()
    agent = start(llm, mcp)
    decide(agent, decision="reject", reason="spinach is seasonal")

    assert mcp.called == []                             # never ran
    messages = asyncio.run(agent.aget_state(CONFIG)).values["messages"]
    assert "rejected" in messages[-2].content           # the LLM was told "not run"
    assert "spinach is seasonal" in messages[-2].content  # ... and why
    assert messages[-1].content == "OK, I did not reorder."


def test_run_until_pause_reports_waiting_then_done():
    llm = FakeLLM(tool_call("create_reorder_request", dict(REORDER)),
                  AIMessage(content="Created 1 request."))
    agent = agent_module.build_agent(llm, FakeMCP(), TOOLS)

    first = asyncio.run(agent_module.run_until_pause(
        agent, {"messages": [HumanMessage("reorder")]}, CONFIG))
    assert first["status"] == "waiting_for_human"
    assert first["pending_actions"][0]["args"]["qty"] == 34

    second = asyncio.run(agent_module.run_until_pause(
        agent, Command(resume={"decision": "approve"}), CONFIG))
    assert second["status"] == "done"
    assert second["answer"] == "Created 1 request."
    assert [s["step"] for s in second["steps"]] == ["human approved", "tool result",
                                                    "final answer"]


def test_an_empty_tool_result_is_said_clearly():
    # An empty list comes back from MCP with no text blocks at all
    empty = SimpleNamespace(content=[])
    assert agent_module.result_to_text(empty) == "No results: the tool ran fine but found nothing."


def test_empty_argument_names_are_removed():
    llm = FakeLLM(tool_call("find_stock_risks", {"": {}}), AIMessage(content="done"))
    agent = start(llm, FakeMCP())
    messages = asyncio.run(agent.aget_state(CONFIG)).values["messages"]
    assert messages[1].tool_calls[0]["args"] == {}
