"""Routes for the admin page."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api import Config, Db, Login, _text, message_out
from app.auth import ADMIN, admin, limiter, matches, set_cookie
from app.models import Conversation, Customer, Message, Ticket, TicketMessage
from app.tracing import get_tracer, tracing_enabled

public = APIRouter(prefix="/api/admin")
router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


class StatusIn(BaseModel):
    status: Literal["open", "pending", "resolved", "closed"]


class ReplyIn(BaseModel):
    body: _text(2000)


@public.post("/login", status_code=204)
def login(body: Login, response: Response, settings: Config) -> None:
    limiter.check("admin-login", 10, 60)
    if not matches(body.code, settings.admin_password.get_secret_value()):
        raise HTTPException(401, "That password is not right.")
    set_cookie(response, ADMIN, {"admin": True})


@router.get("/stats")
def stats(db: Db) -> dict:
    rows = db.execute(
        select(Message.meta, Message.feedback).where(
            Message.role == "assistant", Message.meta.has_key("latency_ms")
        )
    ).all()
    latencies = sorted(meta["latency_ms"] for meta, _ in rows)
    return {
        "replies": len(rows),
        "median_latency_ms": latencies[len(latencies) // 2] if latencies else None,
        "escalated": sum(bool(meta.get("escalated")) for meta, _ in rows),
        "errors": sum(bool(meta.get("error")) for meta, _ in rows),
        "thumbs_up": sum(f == 1 for _, f in rows),
        "thumbs_down": sum(f == -1 for _, f in rows),
        "open_tickets": db.scalar(
            select(func.count()).select_from(Ticket).where(Ticket.status.in_(["open", "pending"]))
        ),
    }


@router.get("/tickets")
def tickets(db: Db) -> list[dict]:
    rows = db.execute(
        select(Ticket, Customer.name)
        .join(Customer, Customer.customer_id == Ticket.customer_id)
        .order_by(Ticket.created_at.desc())
        .limit(200)
    )
    return [_ticket(t, name) for t, name in rows]


def _ticket(ticket: Ticket, customer_name: str) -> dict:
    return {
        "ticket_id": ticket.ticket_id,
        "customer": customer_name,
        "order_id": ticket.order_id,
        "conversation_id": ticket.conversation_id,
        "issue": ticket.issue,
        "status": ticket.status,
        "priority": ticket.priority,
        "escalated": ticket.escalated,
        "created_at": ticket.created_at.isoformat(),
        "messages": [
            {"author": m.author, "body": m.body, "created_at": m.created_at.isoformat()}
            for m in ticket.messages
        ],
    }


def _get_ticket(db: Session, ticket_id: str) -> Ticket:
    ticket = db.get(Ticket, ticket_id)
    if ticket is None:
        raise HTTPException(404, "Ticket not found.")
    return ticket


@router.patch("/tickets/{ticket_id}", status_code=204)
def set_status(ticket_id: str, body: StatusIn, db: Db) -> None:
    _get_ticket(db, ticket_id).status = body.status
    db.commit()


@router.post("/tickets/{ticket_id}/messages", status_code=201)
def reply(ticket_id: str, body: ReplyIn, db: Db) -> dict:
    ticket = _get_ticket(db, ticket_id)
    db.add(TicketMessage(ticket_id=ticket.ticket_id, author="human", body=body.body))
    if ticket.status == "open":
        ticket.status = "pending"
    db.commit()
    db.refresh(ticket)
    return _ticket(ticket, db.get_one(Customer, ticket.customer_id).name)


@router.get("/conversations")
def conversations(db: Db) -> list[dict]:
    rows = db.execute(
        select(Conversation, Customer.name)
        .join(Customer, Customer.customer_id == Conversation.customer_id)
        .where(Conversation.messages.any())
        .order_by(Conversation.created_at.desc())
        .limit(100)
    )
    return [
        {
            "conversation_id": c.conversation_id,
            "customer": name,
            "title": c.messages[0].content[:100],
            "messages": len(c.messages),
            "escalated": any(m.meta.get("escalated") for m in c.messages),
            "thumbs_down": any(m.feedback == -1 for m in c.messages),
            "created_at": c.created_at.isoformat(),
        }
        for c, name in rows
    ]


@router.get("/conversations/{conversation_id}")
def conversation(conversation_id: str, db: Db) -> dict:
    found = db.get(Conversation, conversation_id)
    if found is None:
        raise HTTPException(404, "Conversation not found.")
    messages = []
    for m in found.messages:
        trace_id = m.meta.get("trace_id")
        url = None
        if trace_id and tracing_enabled():
            url = get_tracer().get_trace_url(trace_id=trace_id)
        messages.append({**message_out(m), "meta": m.meta, "trace_url": url})
    return {"conversation_id": conversation_id, "messages": messages}
