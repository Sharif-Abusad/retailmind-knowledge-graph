"""
agent.py - Steps 12 + 13: an AI AGENT that thinks, uses MCP tools, and TAKES ACTION,
with a HUMAN IN THE LOOP for every change.

Run (from the project folder):
    .venv/Scripts/python.exe -m src.agent "Check for stock-out risks and reorder what is needed"
    .venv/Scripts/python.exe -m src.agent            (then type your task)
The same agent is the API's one door: POST /agent for any question or task,
POST /agent/decide to approve, edit or reject a change (see src/api.py, Step 13).

WORKFLOW vs AGENT
    graph_qa.py is a WORKFLOW: the steps are fixed in code (write Cypher -> run -> explain).
    This file is an AGENT: the LLM decides, step by step, WHICH TOOL to call next,
    looks at the result, and decides again - until the task is done.

WHERE THE TOOLS COME FROM: MCP
    The agent starts our MCP server (src/mcp_server.py) and asks it
    "which tools do you have?". It gets 8 tools with their descriptions and
    gives them to the LLM. When the LLM picks a tool, the agent sends
    "call_tool" to the MCP server, which runs it on Neo4j.
    No tool code lives in this file: any MCP server could be plugged in.

        you --task--> AGENT (LangGraph + Groq LLM) --MCP--> mcp_server.py --> Neo4j

WHAT IS LANGGRAPH?
    A library to build an agent as a GRAPH (a flowchart): boxes are steps
    ("nodes"), arrows say which step comes next ("edges"). Our flowchart:

        START --> [agent] --no tool needed------------------------> END (final answer)
                    ^   |
                    |   +--read tool (safe)---------> [tools] --+
                    |   |                                       |
                    |   +--ACTION tool--> [approve] --approve/edit--> [tools]
                    |                        |                  |
                    +------------------------+-- reject --------+
                     (every result goes back to [agent], which decides again)

    [agent]   the LLM reads everything so far and picks the next tool (or answers)
    [approve] pauses and asks a HUMAN before any tool that CHANGES data
    [tools]   runs the chosen tools through MCP and stores the results

HUMAN IN THE LOOP (Step 13)
    The agent reads freely, but before it CHANGES data a human decides:
        approve  -> the action runs as planned
        edit     -> the human changes the quantity first, then it runs
        reject   -> nothing is written; the agent is told WHY (the reason)
    The decision is saved on the ReorderRequest (approvedBy, editedFrom):
    an audit trail of who allowed what.

SAFETY
    - Only create_reorder_request changes data, and it always needs a human decision.
    - MAX_STEPS stops an agent that goes round in circles.
"""

import asyncio
import json
import sys
from typing import Annotated, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_groq import ChatGroq
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from src.config import LLM_MODEL, PROJECT_ROOT

# Tools that CHANGE data. The agent must get a human decision before running them.
ACTION_TOOLS = {"create_reorder_request"}

MAX_STEPS = 25   # max boxes visited in the flowchart for one task (stops endless loops)

# How to start our MCP server (used by the terminal AND by the API)
MCP_SERVER = StdioServerParameters(command=sys.executable, args=["-m", "src.mcp_server"],
                                   cwd=str(PROJECT_ROOT))

# The agent's job description (the LLM reads this before every decision).
SYSTEM_PROMPT = """You are RetailMind's assistant. You use tools to look at the company
knowledge graph. You answer QUESTIONS, and you can also DO TASKS that change data.

Questions (for example "Which suppliers are unreliable?"):
- Use the read tools and answer. ask_graph answers any question about the business
  data; search_reviews finds what customers say; get_context and get_business_rules
  explain concepts and rules.
- Do NOT change any data when you were only asked a question.

Tasks that change data (for example "Reorder the low-stock products"):
- Before acting on a business concept, call get_context (for example "Inventory")
  to learn the business rules that apply.
- Look at the data with the read tools first. Never invent store ids, skus or numbers:
  only use values a tool returned.
- To fix a stock-out risk, call create_reorder_request once per risky product,
  with the suggestedQty and a one-sentence reason that names the rule.
  Each product gets ONE request: never ask again for a product that is already
  done (created, edited or rejected).
- A human reviews every change. They may change the quantity, or reject it with a
  reason. A quantity changed by the human is FINAL. If the human rejects an action,
  do not try it again, and mention their reason in your summary.
- Finish with a short summary: what you found, what you did, and why."""


# ----------------------------------------------------------------------
# 1) The agent's memory: the STATE
#    One list of messages: the task, every LLM decision, every tool result.
#    add_messages = "when a step returns new messages, ADD them to the list"
#    (a message with the SAME id as an old one REPLACES it - used by "edit").
# ----------------------------------------------------------------------
class AgentState(TypedDict):
    messages: Annotated[list, add_messages]


# ----------------------------------------------------------------------
# 2) MCP tools -> a format the LLM understands
# ----------------------------------------------------------------------
def mcp_tool_to_llm_tool(tool):
    """Turn one MCP tool (name, description, input schema) into the
    'function' format the LLM uses for tool calling."""
    return {"type": "function",
            "function": {"name": tool.name,
                         "description": tool.description or "",
                         "parameters": tool.input_schema}}


def result_to_text(result):
    """An MCP tool result is a list of content blocks: join their text.
    An EMPTY list comes back with no text at all, and a blank result makes the
    LLM call the same tool again and again. So we say clearly that it was empty."""
    text = "\n".join(block.text for block in result.content if hasattr(block, "text"))
    return text or "No results: the tool ran fine but found nothing."


# ----------------------------------------------------------------------
# 3) The human's decision
#    A small dict, the same for the terminal and the API:
#      {"decision": "approve"}
#      {"decision": "edit",   "qty": 30}
#      {"decision": "reject", "reason": "spinach is seasonal"}
#    plus "reviewer": the name saved as approvedBy (default "human").
# ----------------------------------------------------------------------
def apply_decision(message, decision):
    """Return a COPY of the LLM's message with the human's decision written into
    every action call: the new qty (edit) and who approved it (audit trail)."""
    checked = message.model_copy(deep=True)       # same id -> it replaces the original
    for call in checked.tool_calls:
        if call["name"] in ACTION_TOOLS:
            if decision["decision"] == "edit":
                call["args"]["edited_from"] = call["args"].get("qty", 0)
                call["args"]["qty"] = decision["qty"]
            call["args"]["approved_by"] = decision.get("reviewer") or "human"
    return checked


def human_note(args):
    """A plain sentence telling the LLM what the human decided, put in front of
    the tool result. Without it the LLM only sees "created", forgets that a human
    changed its number, and may ask again with its own quantity."""
    if "approved_by" not in args:
        return ""                                  # a read tool: no human involved
    note = f"Approved by {args['approved_by']}. "
    if args.get("edited_from"):
        note += (f"The human changed qty from {args['edited_from']} to {args['qty']}; "
                 "that is final, do not request this product again. ")
    return note


# ----------------------------------------------------------------------
# 4) Build the LangGraph flowchart
#    llm = the chat model, mcp = a connected MCP client, tools = its tool list.
# ----------------------------------------------------------------------
def build_agent(llm, mcp, tools):
    llm_with_tools = llm.bind_tools([mcp_tool_to_llm_tool(t) for t in tools])

    # ---- Node 1: [agent] - the LLM decides the next step ----
    async def agent_node(state):
        """Send the job description + all messages so far to the LLM.
        Its reply either asks for tool calls, or is the final answer."""
        reply = await llm_with_tools.ainvoke([SystemMessage(SYSTEM_PROMPT)] + state["messages"])
        # For tools with no inputs, the model sometimes sends {"": {}}: drop empty names
        for call in reply.tool_calls:
            call["args"] = {k: v for k, v in call["args"].items() if k}
        return {"messages": [reply]}

    # ---- Node 2: [approve] - the HUMAN decides: approve, edit or reject ----
    def approve_node(state):
        """Pause the graph and show the planned actions to the human.
        interrupt() stops here; the terminal or the API asks the human,
        then resumes the graph with their decision."""
        last = state["messages"][-1]
        decision = interrupt([{"tool": c["name"], "args": c["args"]}
                              for c in last.tool_calls if c["name"] in ACTION_TOOLS])

        if decision["decision"] == "reject":
            # Every tool call needs an answer, so tell the LLM "not run" + the reason
            note = "NOT RUN: the human rejected this action."
            if decision.get("reason"):
                note += f" Reason: {decision['reason']}"
            rejected = [ToolMessage(content=note, tool_call_id=c["id"], name=c["name"])
                        for c in last.tool_calls]
            return Command(goto="agent", update={"messages": rejected})

        # approve or edit -> write the decision into the calls, then run them
        return Command(goto="tools", update={"messages": [apply_decision(last, decision)]})

    # ---- Node 3: [tools] - run the chosen tools through MCP ----
    async def tools_node(state):
        """For each tool the LLM chose: send call_tool to the MCP server,
        and store the result as a ToolMessage (linked to the call by its id)."""
        results = []
        for call in state["messages"][-1].tool_calls:
            result = await mcp.call_tool(call["name"], call["args"])
            results.append(ToolMessage(content=human_note(call["args"]) + result_to_text(result),
                                       tool_call_id=call["id"], name=call["name"]))
        return {"messages": results}

    # ---- The arrows: after [agent], where do we go? ----
    def next_step(state):
        """No tool calls -> finished. An action tool -> ask the human first.
        Only read tools -> run them straight away."""
        calls = state["messages"][-1].tool_calls
        if not calls:
            return END
        if any(c["name"] in ACTION_TOOLS for c in calls):
            return "approve"
        return "tools"

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("approve", approve_node, destinations=("tools", "agent"))
    graph.add_node("tools", tools_node)
    graph.add_edge(START, "agent")                   # always start by thinking
    graph.add_conditional_edges("agent", next_step, ["approve", "tools", END])
    graph.add_edge("tools", "agent")                 # after tools, think again
    # The checkpointer saves the state at every step, so the graph can PAUSE
    # at interrupt() and continue later (even minutes later, from the API).
    return graph.compile(checkpointer=InMemorySaver())


# ----------------------------------------------------------------------
# 5) Run the graph until it FINISHES or WAITS FOR A HUMAN
#    Used by the terminal (below) and by the API (src/api.py).
# ----------------------------------------------------------------------
def describe_step(node, update):
    """Turn one finished box of the flowchart into simple step records."""
    steps = []
    for msg in (update or {}).get("messages", []):
        if node == "agent" and msg.tool_calls:
            steps += [{"step": "agent decides", "tool": c["name"], "args": c["args"]}
                      for c in msg.tool_calls]
        elif node == "agent":
            steps.append({"step": "final answer", "text": msg.content})
        elif node == "tools":
            steps.append({"step": "tool result", "tool": msg.name, "result": msg.content})
        elif node == "approve" and msg.type == "tool":
            steps.append({"step": "not run", "tool": msg.name, "result": msg.content})
        elif node == "approve":
            steps += [{"step": "human approved", "tool": c["name"], "args": c["args"]}
                      for c in msg.tool_calls if c["name"] in ACTION_TOOLS]
    return steps


async def run_until_pause(agent, next_input, config, on_step=None):
    """Run the flowchart. Stops when the agent is done, or when it needs a human.
    next_input = the first task, or Command(resume=decision) to continue.
    on_step = optional function called with each step as soon as it happens.
    Returns {"status", "steps", "pending_actions", "answer"}."""
    steps = []
    try:
        async for event in agent.astream(next_input, config, stream_mode="updates"):
            for node, update in event.items():
                if node == "__interrupt__":
                    continue                      # the pause itself, handled below
                for step in describe_step(node, update):
                    steps.append(step)
                    if on_step:
                        on_step(step)
    except GraphRecursionError:
        return {"status": "stopped", "steps": steps, "pending_actions": [],
                "answer": f"Stopped: the agent used more than {MAX_STEPS} steps."}

    state = await agent.aget_state(config)
    if state.interrupts:                          # paused at [approve]
        return {"status": "waiting_for_human", "steps": steps,
                "pending_actions": state.interrupts[0].value, "answer": None}
    return {"status": "done", "steps": steps, "pending_actions": [],
            "answer": state.values["messages"][-1].content}


# ----------------------------------------------------------------------
# 6) The terminal version (works for questions too: python -m src.agent "Which suppliers are unreliable?"): print each step, ask the human with input()
# ----------------------------------------------------------------------
def print_step(step):
    """Print one step in plain words (tool results are cut to 600 characters)."""
    kind = step["step"]
    if kind == "agent decides":
        print(f"\n[AGENT decides] call {step['tool']}({json.dumps(step['args'])})")
    elif kind == "human approved":
        print(f"[HUMAN approved] {step['tool']}({json.dumps(step['args'])})")
    elif kind == "tool result":
        text = step["result"]
        print(f"[TOOL RESULT from {step['tool']}]\n{text if len(text) < 600 else text[:600] + ' ...'}")
    elif kind == "not run":
        print(f"[NOT RUN] {step['tool']}: {step['result']}")
    elif kind == "final answer":
        print(f"\n[FINAL ANSWER]\n{step['text']}")


def ask_human(actions):
    """Show the planned actions and ask: approve, edit the quantity, or reject.
    Returns the decision dict (see section 3)."""
    print("\n[HUMAN DECISION NEEDED] The agent wants to CHANGE data:")
    for a in actions:
        print(f"   {a['tool']}({json.dumps(a['args'])})")
    can_edit = len(actions) == 1                 # editing is for one action at a time
    choices = "y = approve / n = reject" + (" / e = edit qty" if can_edit else "")
    answer = input(f"Your decision ({choices}): ").strip().lower()

    if answer in ("y", "yes"):
        return {"decision": "approve", "reviewer": "human (terminal)"}
    if answer in ("e", "edit") and can_edit:
        while True:
            qty = input("New quantity: ").strip()
            if qty.isdigit() and int(qty) > 0:
                return {"decision": "edit", "qty": int(qty), "reviewer": "human (terminal)"}
            print("Please type a whole number above 0.")
    reason = input("Reason for rejecting (optional): ").strip()
    return {"decision": "reject", "reason": reason}


async def run(task):
    """Run one task in the terminal, from start to finish."""
    async with Client(MCP_SERVER) as mcp:        # start our MCP server and connect
        tools = (await mcp.list_tools()).tools
        print(f"Connected to MCP server: {len(tools)} tools -> {', '.join(t.name for t in tools)}")

        llm = ChatGroq(model=LLM_MODEL, temperature=0)
        agent = build_agent(llm, mcp, tools)
        config = {"configurable": {"thread_id": "task-1"}, "recursion_limit": MAX_STEPS}

        result = await run_until_pause(agent, {"messages": [HumanMessage(task)]},
                                       config, on_step=print_step)
        while result["status"] == "waiting_for_human":
            decision = ask_human(result["pending_actions"])
            result = await run_until_pause(agent, Command(resume=decision),
                                           config, on_step=print_step)
        if result["status"] == "stopped":
            print(f"\n{result['answer']}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    task = " ".join(sys.argv[1:]) or input("Task for the agent: ")
    asyncio.run(run(task))


if __name__ == "__main__":
    main()
