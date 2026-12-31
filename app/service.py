"""One chat turn: load history, run the agent, store what happened. Used by the API and evals."""

import json

from sqlalchemy.orm import Session

from app.agent import AgentReply, answer
from app.config import Settings
from app.llm import LLM
from app.models import Conversation, Message
from app.tools import ToolContext
from app.tracing import tracing_enabled

HISTORY = 12


def handle_message(
    db: Session, conversation: Conversation, text: str, settings: Settings, llm: LLM
) -> tuple[Message, AgentReply]:
    history = chat_history(conversation.messages[-HISTORY:])
    db.add(
        Message(conversation_id=conversation.conversation_id, role="user", content=text, meta={})
    )
    db.commit()  # keep what the customer wrote, whatever happens next

    ctx = ToolContext(
        db,
        conversation.customer_id,
        conversation.conversation_id,
        settings.demo_today,
        settings.search_mode,
        settings.search_top_k,
    )
    reply = answer(text, history, ctx, llm, settings)
    message = Message(
        conversation_id=conversation.conversation_id,
        role="assistant",
        content=reply.text,
        meta={
            "tool_calls": reply.tool_calls,
            "sources": reply_sources(reply.tool_calls),
            "ticket_id": reply.ticket_id,
            "escalated": reply.escalated,
            "escalation_rule": reply.escalation_rule,
            "check_failures": reply.check_failures,
            "llm_calls": reply.llm_calls,
            "input_tokens": reply.input_tokens,
            "output_tokens": reply.output_tokens,
            "latency_ms": reply.latency_ms,
            "trace_id": reply.trace_id if tracing_enabled() else None,
            "error": reply.error,
        },
    )
    db.add(message)
    db.commit()
    db.refresh(conversation)
    return message, reply


def chat_history(messages: list[Message]) -> list[dict]:
    """Earlier turns, with the tool calls behind each answer.

    Without them the model sees itself answering from nowhere, and stops using its tools.
    """
    history: list[dict] = []
    for m in messages:
        calls = (m.meta or {}).get("tool_calls") or []
        if calls:
            ids = [f"past-{m.id}-{n}" for n in range(len(calls))]
            history.append(
                {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": i,
                            "type": "function",
                            "function": {
                                "name": c["name"],
                                "arguments": json.dumps(c["arguments"]),
                            },
                        }
                        for i, c in zip(ids, calls, strict=True)
                    ],
                }
            )
            history += [
                {
                    "role": "tool",
                    "tool_call_id": i,
                    "content": json.dumps(c["result"], ensure_ascii=False),
                }
                for i, c in zip(ids, calls, strict=True)
            ]
        history.append({"role": m.role, "content": m.content})
    return history


def reply_sources(tool_calls: list[dict]) -> list[str]:
    """Titles of the policies the agent read, best match first."""
    titles = [
        r["title"]
        for call in tool_calls
        if call["name"] == "search_policies"
        for r in call["result"].get("results", [])[:2]
    ]
    return list(dict.fromkeys(titles))
