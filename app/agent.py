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
from app.guards import as_evidence, claims_ticket, is_stalling, must_escalate, unsupported_claims
from app.llm import LLM
from app.models import Customer
from app.prompts import system_prompt
from app.tools import TOOLS, ToolContext, open_ticket, run_tool
from app.tracing import get_tracer

log = logging.getLogger(__name__)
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
    retry_step: int
    force_tool: bool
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


def _orders_in(text: str) -> set[str]:
    return {o.upper() for o in re.findall(r"\bORD-\d+\b", text, re.IGNORECASE)}


def _reference(state: State, deps: Deps) -> dict:
    """Give the model the customer's orders and the closest policies before it starts.

    Left to ask for them, it sometimes answers from memory. Shown as finished tool calls, they
    made it skip the remaining steps (see the experiments in the README), so they go in the
    system prompt instead.
    """
    if not deps.settings.auto_context:
        return {}
    evidence = [*state["evidence"]]
    orders = _call_tool(deps, evidence, "list_my_orders", {}, by="rule")
    query = {"query": state["question"][:300]}
    policies = _call_tool(deps, evidence, "search_policies", query, by="rule")
    text = "\n\nThis customer's orders:\n" + json.dumps(orders["orders"], ensure_ascii=False)
    mine = {o["order_id"] for o in orders["orders"]}
    if unknown := sorted(_orders_in(state["question"]) - mine):
        text += (
            f"\n\nNot on this customer's account: {', '.join(unknown)}. Say you cannot find it. "
            "Do not give details of another order in its place."
        )
    if results := policies.get("results"):
        text += "\n\nPolicies that may apply to the latest message:\n" + "\n\n".join(
            f"[{r['title']}: {r['section']}]\n{r['text']}" for r in results
        )
    system, *rest = state["messages"]
    return {
        "messages": [{"role": "system", "content": system["content"] + text}, *rest],
        "evidence": evidence,
    }


def rules(state: State, runtime: Runtime[Deps]) -> dict:
    update = _reference(state, runtime.context)
    reason = must_escalate(state["question"])
    runtime.context.reply.escalation_rule = reason
    if reason is None:
        return update
    note = (
        f"\n\nCompany rule: this message must go to a person ({reason}). Call escalate_to_human "
        "now, with the affected order if you can tell which it is. Then say sorry for the "
        "trouble, give the ticket number and say what happens next. Do not claim an outcome."
    )
    system, *rest = update.get("messages", state["messages"])
    return update | {"messages": [{"role": "system", "content": system["content"] + note}, *rest]}


def think(state: State, runtime: Runtime[Deps]) -> dict:
    deps = runtime.context
    out_of_steps = state["steps"] >= deps.settings.agent_max_steps
    # When a person must take over, an ordinary ticket is the wrong tool, so do not offer it.
    hidden = {"create_support_ticket"} if deps.reply.escalation_rule else set()
    schemas = None if out_of_steps else [t.schema() for t in TOOLS.values() if t.name not in hidden]
    with get_tracer().start_as_current_observation(
        name="think", as_type="generation", model=deps.llm.model, input=state["messages"]
    ) as span:
        result = deps.llm.chat(
            state["messages"],
            tools=schemas,
            thinking=deps.settings.agent_thinking,
            # A reply that failed its check for want of a lookup or ticket must act now.
            require_tool=bool(schemas)
            and state["retried"]
            and state["steps"] == state["retry_step"]
            and state["force_tool"],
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
        no_ticket = deps.reply.ticket_id is None and "TKT-" not in "".join(state["evidence"])
        if no_ticket and claims_ticket(state["draft"]):
            problems.append("it says a ticket exists, but you did not create one; create it now")
        if "```" in state["draft"]:
            problems.append(
                "it contains code; politely decline anything that is not ShopEase support"
            )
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
        "retry_step": state["steps"],
        "force_tool": not any(c["by"] == "model" for c in deps.reply.tool_calls)
        or any("call the tool now" in p or "create it now" in p for p in problems),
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
        "retry_step": -1,
        "force_tool": False,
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
