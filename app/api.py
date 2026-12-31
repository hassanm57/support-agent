"""Routes for the customer chat."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.actions import ActionNotFound, resolve_action
from app.agent import answer
from app.auth import ADMIN, VISITOR, Visitor, customer, limiter, matches, new_visitor, visitor
from app.config import Settings, get_settings
from app.db import get_session
from app.llm import LLM, get_llm
from app.models import Conversation, Customer, Message, Order, PendingAction, Ticket
from app.tools import ToolContext, open_ticket, order_dict, ticket_dict
from app.tracing import get_tracer, tracing_enabled

router = APIRouter(prefix="/api")
Db = Annotated[Session, Depends(get_session)]
Config = Annotated[Settings, Depends(get_settings)]
Me = Annotated[Visitor, Depends(customer)]
HISTORY = 12


def _text(max_length: int, min_length: int = 1):
    return Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=min_length, max_length=max_length),
    ]


class Login(BaseModel):
    code: _text(200)


class PickCustomer(BaseModel):
    customer_id: _text(20)


class ChatIn(BaseModel):
    message: _text(2000)
    conversation_id: str | None = None


class Decision(BaseModel):
    confirm: bool


class FeedbackIn(BaseModel):
    value: Literal[-1, 1]


class TicketIn(BaseModel):
    summary: _text(1000, 5)
    order_id: str | None = None


def message_out(message: Message) -> dict:
    meta = message.meta or {}
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "created_at": message.created_at.isoformat(),
        "feedback": message.feedback,
        "ticket_id": meta.get("ticket_id"),
        "sources": meta.get("sources", []),
    }


def action_out(action: PendingAction | None) -> dict | None:
    if action is None:
        return None
    return {
        "action_id": action.action_id,
        "kind": action.kind,
        "order_id": action.order_id,
        "new_address": action.new_address,
    }


def _pending(db: Session, conversation_id: str) -> PendingAction | None:
    return db.scalar(
        select(PendingAction).where(
            PendingAction.conversation_id == conversation_id, PendingAction.status == "pending"
        )
    )


def _conversation(db: Session, conversation_id: str, customer_id: str) -> Conversation:
    found = db.scalar(
        select(Conversation).where(
            Conversation.conversation_id == conversation_id,
            Conversation.customer_id == customer_id,
        )
    )
    if found is None:
        raise HTTPException(404, "Conversation not found.")
    return found


@router.post("/login", status_code=204)
def login(body: Login, response: Response, settings: Config) -> None:
    limiter.check("login", 15, 60)
    if not matches(body.code, settings.access_code.get_secret_value()):
        raise HTTPException(401, "That access code is not right.")
    new_visitor(response)


@router.post("/logout", status_code=204)
def logout(response: Response) -> None:
    response.delete_cookie(VISITOR)
    response.delete_cookie(ADMIN)


@router.get("/customers")
def customers(db: Db, _: Annotated[Visitor, Depends(visitor)]) -> list[dict]:
    rows = db.scalars(select(Customer).order_by(Customer.customer_id))
    return [{"customer_id": c.customer_id, "name": c.name} for c in rows]


@router.post("/session", status_code=204)
def pick_customer(
    body: PickCustomer, response: Response, db: Db, who: Annotated[Visitor, Depends(visitor)]
) -> None:
    if db.get(Customer, body.customer_id) is None:
        raise HTTPException(404, "Customer not found.")
    new_visitor(response, body.customer_id, who.session_id)


@router.get("/me")
def me(db: Db, who: Annotated[Visitor, Depends(visitor)]) -> dict:
    found = db.get(Customer, who.customer_id) if who.customer_id else None
    return {"customer": {"customer_id": found.customer_id, "name": found.name} if found else None}


@router.get("/orders")
def orders(db: Db, who: Me) -> list[dict]:
    rows = db.scalars(
        select(Order).where(Order.customer_id == who.customer_id).order_by(Order.ordered_on.desc())
    )
    return [order_dict(o) for o in rows]


@router.get("/tickets")
def tickets(db: Db, who: Me) -> list[dict]:
    rows = db.scalars(
        select(Ticket)
        .where(Ticket.customer_id == who.customer_id)
        .order_by(Ticket.created_at.desc())
    )
    return [ticket_dict(t) for t in rows]


@router.post("/tickets", status_code=201)
def new_ticket(body: TicketIn, db: Db, who: Me, settings: Config) -> dict:
    """Works without the model, so customers are never stuck."""
    limiter.check(f"ticket:{who.session_id}", 5, 60)
    conversation = Conversation(customer_id=who.customer_id)
    db.add(conversation)
    db.flush()
    ctx = ToolContext(db, who.customer_id, conversation.conversation_id, settings.demo_today)
    result = open_ticket(ctx, body.summary, body.order_id or None, escalated=False)
    if "error" in result:
        raise HTTPException(404, result["error"])
    db.commit()
    return {"ticket_id": result["ticket_id"]}


@router.get("/conversations")
def conversations(db: Db, who: Me) -> list[dict]:
    rows = db.scalars(
        select(Conversation)
        .where(Conversation.customer_id == who.customer_id, Conversation.messages.any())
        .order_by(Conversation.created_at.desc())
        .limit(30)
    )
    return [
        {
            "conversation_id": c.conversation_id,
            "title": c.messages[0].content[:80],
            "created_at": c.created_at.isoformat(),
        }
        for c in rows
    ]


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, db: Db, who: Me) -> dict:
    found = _conversation(db, conversation_id, who.customer_id)
    return {
        "conversation_id": found.conversation_id,
        "messages": [message_out(m) for m in found.messages],
        "pending_action": action_out(_pending(db, conversation_id)),
    }


@router.post("/chat")
def chat(
    body: ChatIn, db: Db, who: Me, settings: Config, llm: Annotated[LLM, Depends(get_llm)]
) -> dict:
    limiter.check(f"chat:{who.session_id}", settings.chats_per_minute, 60)
    limiter.check("chat:minute", settings.chats_per_minute * 2, 60)
    limiter.check("chat:day", settings.chats_per_day, 86400)
    if body.conversation_id:
        found = _conversation(db, body.conversation_id, who.customer_id)
    else:
        found = Conversation(customer_id=who.customer_id)
        db.add(found)
        db.flush()
    history = chat_history(found.messages[-HISTORY:])
    user_message = Message(
        conversation_id=found.conversation_id, role="user", content=body.message, meta={}
    )
    db.add(user_message)
    db.commit()

    ctx = ToolContext(
        db, who.customer_id, found.conversation_id, settings.demo_today,
        settings.search_mode, settings.search_top_k,
    )
    reply = answer(body.message, history, ctx, llm, settings)
    message = Message(
        conversation_id=found.conversation_id, role="assistant", content=reply.text,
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
    return {
        "conversation_id": found.conversation_id,
        "message": message_out(message),
        "pending_action": action_out(_pending(db, found.conversation_id)),
    }


def chat_history(messages: list[Message]) -> list[dict]:
    """Earlier turns, with the tool calls behind each answer.

    Without them the model sees itself answering from nowhere, and stops using its tools.
    """
    history: list[dict] = []
    for m in messages:
        calls = (m.meta or {}).get("tool_calls") or []
        if calls:
            ids = [f"past-{m.id}-{n}" for n in range(len(calls))]
            history.append({
                "role": "assistant", "content": "",
                "tool_calls": [
                    {"id": i, "type": "function",
                     "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}}
                    for i, c in zip(ids, calls, strict=True)
                ],
            })
            history += [
                {"role": "tool", "tool_call_id": i,
                 "content": json.dumps(c["result"], ensure_ascii=False)}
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


@router.post("/actions/{action_id}")
def decide(action_id: str, body: Decision, db: Db, who: Me, settings: Config) -> dict:
    try:
        action, text = resolve_action(
            db, action_id, who.customer_id, body.confirm, settings.demo_today
        )
    except ActionNotFound:
        raise HTTPException(404, "This request is no longer waiting for an answer.") from None
    message = Message(
        conversation_id=action.conversation_id, role="assistant", content=text,
        meta={"action": action.kind, "action_status": action.status},
    )
    db.add(message)
    db.commit()
    return {"message": message_out(message), "status": action.status}


@router.post("/messages/{message_id}/feedback", status_code=204)
def feedback(message_id: int, body: FeedbackIn, db: Db, who: Me) -> None:
    message = db.scalar(
        select(Message)
        .join(Conversation, Conversation.conversation_id == Message.conversation_id)
        .where(
            Message.id == message_id, Message.role == "assistant",
            Conversation.customer_id == who.customer_id,
        )
    )
    if message is None:
        raise HTTPException(404, "Message not found.")
    message.feedback = body.value
    db.commit()
    if trace_id := message.meta.get("trace_id"):
        get_tracer().create_score(
            name="user_feedback", value=body.value, trace_id=trace_id,
            score_id=f"feedback-{message.id}",
        )
