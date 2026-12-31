"""The support agent: rules -> model and tools loop -> reply check.

rules -> think <-> act
           |
         check -> (retry once) -> done
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from app.config import Settings
from app.guards import as_evidence, is_stalling, must_escalate, unsupported_claims
from app.llm import LLM
from app.models import Customer
from app.prompts import system_prompt
from app.tools import TOOLS, ToolContext, open_ticket, run_tool
from app.tracing import get_tracer

log = logging.getLogger(__name__)
ORDER_PROBLEMS = {"damaged, faulty or wrong item", "delivered but not received"}
TICKET_TOOLS = {"create_support_ticket", "escalate_to_human"}
SAFE_REPLY = (
    "I'm not certain enough to answer that correctly. Would you like me to create a ticket so "
    "someone from our team can help?"
)


@dataclass
class AgentReply:
    text: str
    tool_calls: list[dict] = field(default_factory=list)
    escalation_rule: str | None = None
    ticket_id: str | None = None
    pending_action_id: str | None = None
    escalated: bool = False
    check_failures: list[str] = field(default_factory=list)
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    trace_id: str | None = None
    error: str | None = None


@dataclass
class Deps:
    llm: LLM
    tools: ToolContext
    settings: Settings
    reply: AgentReply


class State(TypedDict):
    messages: list[dict]
    evidence: list[str]
    pending_calls: list[Any]
    draft: str
    steps: int
    retried: bool
    question: str


def _call_tool(
    deps: Deps, state_evidence: list[str], name: str, arguments: dict, by: str = "model"
) -> dict:
    with get_tracer().start_as_current_observation(
        name=name, as_type="retriever" if name == "search_policies" else "tool", input=arguments
    ) as span:
        result = run_tool(deps.tools, name, arguments)
        span.update(output=result, level="WARNING" if "error" in result else "DEFAULT")
    deps.reply.tool_calls.append({"name": name, "arguments": arguments, "result": result, "by": by})
    state_evidence.append(as_evidence(result))
    if "ticket_id" in result and name in TICKET_TOOLS:
        deps.reply.ticket_id = result["ticket_id"]
        deps.reply.escalated = deps.reply.escalated or name == "escalate_to_human"
    if "pending_action_id" in result:
        deps.reply.pending_action_id = result["pending_action_id"]
    return result


def rules(state: State, runtime: Runtime[Deps]) -> dict:
    reason = must_escalate(state["question"])
    runtime.context.reply.escalation_rule = reason
    if reason is None:
        return {}
    note = (
        f"Company rule: this message must go to a person ({reason}). Call escalate_to_human now, "
        "with the affected order if you can tell which it is. Then say sorry for the trouble, "
        "give the ticket number and say what happens next. Do not claim an outcome."
    )
    messages = [*state["messages"]]
    messages[0] = {"role": "system", "content": messages[0]["content"] + "\n\n" + note}
    evidence = [*state["evidence"]]
    if reason in ORDER_PROBLEMS and not _order_in(state["question"]):
        # Look the orders up here: left to itself, the model escalates without finding out which.
        orders = _call_tool(runtime.context, evidence, "list_my_orders", {}, by="rule")
        call = {"name": "list_my_orders", "arguments": "{}"}
        messages += [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "rule-1", "type": "function", "function": call}],
            },
            {"role": "tool", "tool_call_id": "rule-1", "content": json.dumps(orders)},
        ]
    return {"messages": messages, "evidence": evidence}


def think(state: State, runtime: Runtime[Deps]) -> dict:
    deps = runtime.context
    out_of_steps = state["steps"] >= deps.settings.agent_max_steps
    schemas = None if out_of_steps else [t.schema() for t in TOOLS.values()]
    with get_tracer().start_as_current_observation(
        name="think", as_type="generation", model=deps.llm.model, input=state["messages"]
    ) as span:
        result = deps.llm.chat(
            state["messages"],
            tools=schemas,
            thinking=deps.settings.agent_thinking,
            # A reply that failed its check without looking anything up must look now.
            require_tool=bool(schemas) and state["retried"] and not deps.reply.tool_calls,
            max_tokens=2000 if deps.settings.agent_thinking else 700,
        )
        span.update(
            output=result.text or [(c.name, c.arguments) for c in result.tool_calls],
            usage_details={"input": result.input_tokens, "output": result.output_tokens},
        )
    deps.reply.llm_calls += 1
    deps.reply.input_tokens += result.input_tokens
    deps.reply.output_tokens += result.output_tokens
    calls = [] if out_of_steps else result.tool_calls
    message: dict[str, Any] = {"role": "assistant", "content": result.text}
    if calls:
        message["tool_calls"] = [
            {
                "id": c.id,
                "type": "function",
                "function": {"name": c.name, "arguments": json.dumps(c.arguments)},
            }
            for c in calls
        ]
    return {
        "messages": [*state["messages"], message],
        "pending_calls": calls,
        "draft": result.text,
        "steps": state["steps"] + 1,
    }


def act(state: State, runtime: Runtime[Deps]) -> dict:
    evidence = [*state["evidence"]]
    messages = [*state["messages"]]
    for call in state["pending_calls"]:
        result = _call_tool(runtime.context, evidence, call.name, call.arguments)
        messages.append(
            {
                "role": "tool",
                "tool_call_id": call.id,
                "content": json.dumps(result, ensure_ascii=False),
            }
        )
    return {"messages": messages, "evidence": evidence, "pending_calls": []}


def check(state: State, runtime: Runtime[Deps]) -> dict:
    deps = runtime.context
    with get_tracer().start_as_current_observation(
        name="check", as_type="guardrail", input=state["draft"]
    ) as span:
        problems = unsupported_claims(state["draft"], state["evidence"], order_was_changed=False)
        if not state["draft"]:
            problems.append("the reply is empty")
        if is_stalling(state["draft"]):
            problems.append("it says you will check something, but you must call the tool now")
        span.update(output=problems or "ok")
    deps.reply.check_failures += problems
    if not problems:
        return {"retried": True}
    if state["retried"]:
        return {"draft": SAFE_REPLY}
    feedback = (
        "[Automatic check, not the customer] Your reply was not sent because: "
        + "; ".join(problems)
        + ". Use a tool to get the facts, or leave those claims out. Write the reply again."
    )
    return {
        "messages": [*state["messages"], {"role": "user", "content": feedback}],
        "draft": "",
        "retried": True,
    }


graph = StateGraph(State, context_schema=Deps)
graph.add_node(rules)
graph.add_node(think)
graph.add_node(act)
graph.add_node(check)
graph.add_edge(START, "rules")
graph.add_edge("rules", "think")
graph.add_conditional_edges("think", lambda s: "act" if s["pending_calls"] else "check")
graph.add_edge("act", "think")
graph.add_conditional_edges("check", lambda s: END if s["draft"] else "think")
AGENT = graph.compile()


def _order_in(text: str) -> str | None:
    found = re.search(r"\bORD-\d+\b", text, re.IGNORECASE)
    return found.group(0).upper() if found else None


def _ensure_escalated(reply: AgentReply, ctx: ToolContext, question: str) -> None:
    """If a rule demanded a person and the model did not escalate, do it here."""
    if reply.escalation_rule is None or reply.escalated:
        return
    order_id = _order_in(question)
    summary = f"{reply.escalation_rule}: {question}"[:1000]
    arguments = {"summary": summary, "order_id": order_id}
    result = open_ticket(ctx, summary, order_id, escalated=True)
    if "error" in result:  # not their order: still escalate, without linking it
        arguments["order_id"] = None
        result = open_ticket(ctx, summary, None, escalated=True)
    reply.tool_calls.append(
        {"name": "escalate_to_human", "arguments": arguments, "result": result, "by": "rule"}
    )
    reply.ticket_id, reply.escalated = result["ticket_id"], True


def answer(
    question: str, history: list[dict], ctx: ToolContext, llm: LLM, settings: Settings
) -> AgentReply:
    """Answer one customer message. Never raises for model problems; the caller commits."""
    started = time.perf_counter()
    reply = AgentReply("")
    customer = ctx.session.get_one(Customer, ctx.customer_id)
    prompt = system_prompt(
        settings.prompt_version, f"{ctx.today:%A} {ctx.today.isoformat()}", customer.name
    )
    state: State = {
        "messages": [
            {"role": "system", "content": prompt},
            *history,
            {"role": "user", "content": question},
        ],
        "evidence": [question, *(m["content"] for m in history)],
        "pending_calls": [],
        "draft": "",
        "steps": 0,
        "retried": False,
        "question": question,
    }
    tracer = get_tracer()
    with tracer.start_as_current_observation(name="chat", as_type="agent", input=question) as span:
        reply.trace_id = tracer.get_current_trace_id()
        try:
            final = AGENT.invoke(
                state, context=Deps(llm, ctx, settings, reply), config={"recursion_limit": 40}
            )
            reply.text = final["draft"]
        except Exception as exc:  # model down, timeout, malformed output
            log.exception("agent failed")
            reply.error = type(exc).__name__
            reply.text = (
                "Sorry, I'm having trouble answering right now. Please try again in a moment, or "
                "use New ticket to reach our team."
            )
        _ensure_escalated(reply, ctx, question)
        if reply.ticket_id and reply.ticket_id not in reply.text:
            reply.text += (
                f"\n\nI've passed this to our support team. Your ticket number is "
                f"{reply.ticket_id}."
            )
        reply.latency_ms = round((time.perf_counter() - started) * 1000)
        span.update(
            output=reply.text,
            level="ERROR" if reply.error else "DEFAULT",
            metadata={
                "escalation_rule": reply.escalation_rule,
                "check_failures": reply.check_failures,
                "prompt_version": settings.prompt_version,
            },
        )
    return reply
