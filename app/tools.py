"""Everything the agent can do.

The customer ID always comes from ToolContext (the signed session), never from the model.
Tools that change an order only propose it; app/actions.py applies it after confirmation.
"""

import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.models import Customer, Order, PendingAction, Product, Ticket, TicketMessage
from app.policy import change_blocker, lateness, return_verdict, warranty_note
from app.search import search_chunks


@dataclass
class ToolContext:
    session: Session
    customer_id: str
    conversation_id: str
    today: date
    search_mode: str = "vector"
    search_top_k: int = 8


def _id(prefix: str):
    return Annotated[
        str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=rf"^{prefix}-\d+$")
    ]


OrderId = _id("ORD")
TicketId = _id("TKT")
Summary = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(Args):
    pass


class OrderArgs(Args):
    order_id: OrderId = Field(description="From the customer or list_my_orders. Never guess it.")


class TicketIdArgs(Args):
    ticket_id: TicketId = Field(description="From the customer or list_my_tickets. Never guess it.")


class PolicyArgs(Args):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=300)]


class ProductArgs(Args):
    query: str = Field(default="", max_length=100, description="Product name or keyword")
    category: Literal["headphones", "keyboards", "laptops", "appliances", "accessories"] | None = (
        None
    )
    max_price: float | None = Field(default=None, ge=0)
    in_stock_only: bool = False


class ReturnArgs(OrderArgs):
    opened: bool | None = Field(
        default=None, description="Only if the customer said whether the box or seal was opened"
    )
    used: bool | None = Field(default=None, description="Only if the customer said so")


class TicketArgs(Args):
    summary: Summary = Field(description="The customer's problem in one or two sentences")
    order_id: OrderId | None = Field(
        default=None, description="The affected order, from the customer or list_my_orders"
    )


class CancelArgs(OrderArgs):
    whole_order: bool = Field(
        description="False if the customer only wants to remove or change some of the items"
    )


class AddressArgs(OrderArgs):
    new_address: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=8, max_length=300)
    ] = Field(description="Full address exactly as the customer wrote it")


def _order(ctx: ToolContext, order_id: str) -> Order | None:
    return ctx.session.scalar(
        select(Order).where(Order.order_id == order_id, Order.customer_id == ctx.customer_id)
    )


# The same words whether the order is missing or someone else's, so nothing leaks.
def _no_order(order_id: str) -> dict:
    return {"error": f"No order {order_id} was found on this customer's account."}


def order_dict(order: Order) -> dict:
    return {
        "order_id": order.order_id,
        "status": order.status,
        "tracking_status": order.tracking_status,
        "ordered_on": order.ordered_on.isoformat(),
        "expected_delivery": order.expected_delivery.isoformat(),
        "delivered_on": order.delivered_on.isoformat() if order.delivered_on else None,
        "shipping_address": order.shipping_address,
        "items": [
            {"product": i.product.name, "quantity": i.quantity, "unit_price": f"${i.unit_price}"}
            for i in order.items
        ],
    }


def order_facts(ctx: ToolContext, order: Order) -> dict:
    """What the model sees. A missed due date is not shown as an expected one."""
    facts, late = order_dict(order), lateness(order, ctx.today)
    if late:
        del facts["expected_delivery"]
    for shown, item in zip(facts["items"], order.items, strict=True):
        if note := warranty_note(order, item, ctx.today):
            shown["warranty"] = note
    return facts | late


def search_policies(ctx: ToolContext, args: PolicyArgs) -> dict:
    chunks = search_chunks(ctx.session, args.query, ctx.search_mode, ctx.search_top_k)
    return {
        "results": [
            {"source": c.chunk_id, "title": c.title, "section": c.section, "text": c.content}
            for c in chunks
        ]
    }


def list_my_orders(ctx: ToolContext, args: NoArgs) -> dict:
    orders = ctx.session.scalars(
        select(Order).where(Order.customer_id == ctx.customer_id).order_by(Order.ordered_on.desc())
    )
    return {"orders": [order_facts(ctx, o) for o in orders]}


def get_order_details(ctx: ToolContext, args: OrderArgs) -> dict:
    order = _order(ctx, args.order_id)
    if order is None:
        return _no_order(args.order_id)
    return order_facts(ctx, order)


def get_customer_details(ctx: ToolContext, args: NoArgs) -> dict:
    customer = ctx.session.get_one(Customer, ctx.customer_id)
    return {"customer_id": customer.customer_id, "name": customer.name, "email": customer.email}


def search_products(ctx: ToolContext, args: ProductArgs) -> dict:
    query = select(Product).order_by(Product.price)
    for word in args.query.split():
        # Match singular and plural alike.
        term = word.rstrip("s") if len(word) > 3 else word
        query = query.where(
            or_(
                *(
                    column.icontains(term, autoescape=True)
                    for column in (Product.name, Product.category, Product.description)
                )
            )
        )
    if args.category:
        query = query.where(Product.category == args.category)
    if args.max_price is not None:
        query = query.where(Product.price <= args.max_price)
    if args.in_stock_only:
        query = query.where(Product.stock > 0)
    return {
        "products": [
            {
                "name": p.name,
                "category": p.category,
                "description": p.description,
                "price": f"${p.price}",
                "in_stock": p.stock > 0,
                "warranty_months": p.warranty_months,
                "final_sale": p.return_rule == "final_sale",
            }
            for p in ctx.session.scalars(query.limit(8))
        ]
    }


def check_refund_eligibility(ctx: ToolContext, args: ReturnArgs) -> dict:
    order = _order(ctx, args.order_id)
    if order is None:
        return _no_order(args.order_id)
    return {
        "order_id": order.order_id,
        "items": [
            asdict(return_verdict(order, i, ctx.today, args.opened, args.used))
            | {"warranty": warranty_note(order, i, ctx.today)}
            for i in order.items
        ],
        "next_step": "A person must approve every return or refund. Offer to create a ticket.",
    }


def open_ticket(ctx: ToolContext, summary: str, order_id: str | None, escalated: bool) -> dict:
    """Create a ticket, or add to the one this conversation already opened for the same issue."""
    if order_id and _order(ctx, order_id) is None:
        return _no_order(order_id)
    ticket = ctx.session.scalar(
        select(Ticket)
        .where(
            Ticket.conversation_id == ctx.conversation_id,
            Ticket.customer_id == ctx.customer_id,
            Ticket.status.in_(["open", "pending"]),
            or_(Ticket.order_id == order_id, Ticket.order_id.is_(None), order_id is None),
        )
        .order_by(Ticket.created_at.desc())
        .limit(1)
    )
    created = ticket is None
    if ticket is None:
        ticket = Ticket(
            customer_id=ctx.customer_id,
            conversation_id=ctx.conversation_id,
            order_id=order_id,
            issue=summary,
            priority="high" if escalated else "normal",
            escalated=escalated,
        )
        ctx.session.add(ticket)
    else:
        ticket.order_id = ticket.order_id or order_id
        if escalated:
            ticket.escalated, ticket.priority = True, "high"
    ctx.session.flush()
    ctx.session.add(TicketMessage(ticket_id=ticket.ticket_id, author="agent", body=summary))
    ctx.session.flush()
    return {
        "ticket_id": ticket.ticket_id,
        "status": ticket.status,
        "escalated": ticket.escalated,
        "result": "created" if created else "added to the ticket already open for this issue",
        "reply_target": "within 1 business day (a target, not a guarantee)",
    }


def create_support_ticket(ctx: ToolContext, args: TicketArgs) -> dict:
    return open_ticket(ctx, args.summary, args.order_id, escalated=False)


def escalate_to_human(ctx: ToolContext, args: TicketArgs) -> dict:
    return open_ticket(ctx, args.summary, args.order_id, escalated=True)


def get_ticket_status(ctx: ToolContext, args: TicketIdArgs) -> dict:
    ticket = ctx.session.scalar(
        select(Ticket).where(
            Ticket.ticket_id == args.ticket_id, Ticket.customer_id == ctx.customer_id
        )
    )
    if ticket is None:
        return {"error": f"No ticket {args.ticket_id} was found on this customer's account."}
    return ticket_dict(ticket)


def ticket_dict(ticket: Ticket) -> dict:
    return {
        "ticket_id": ticket.ticket_id,
        "order_id": ticket.order_id,
        "issue": ticket.issue,
        "status": ticket.status,
        "escalated": ticket.escalated,
        "replies_from_support": [m.body for m in ticket.messages if m.author == "human"],
    }


def list_my_tickets(ctx: ToolContext, args: NoArgs) -> dict:
    tickets = ctx.session.scalars(
        select(Ticket)
        .where(Ticket.customer_id == ctx.customer_id)
        .order_by(Ticket.created_at.desc())
        .limit(10)
    )
    return {"tickets": [ticket_dict(t) for t in tickets]}


def _propose(ctx: ToolContext, order_id: str, kind: str, new_address: str | None = None) -> dict:
    order = _order(ctx, order_id)
    if order is None:
        return _no_order(order_id)
    if blocker := change_blocker(order, kind):
        return {"error": blocker}
    ctx.session.execute(
        update(PendingAction)
        .where(
            PendingAction.conversation_id == ctx.conversation_id, PendingAction.status == "pending"
        )
        .values(status="superseded")
    )
    action = PendingAction(
        conversation_id=ctx.conversation_id,
        customer_id=ctx.customer_id,
        order_id=order_id,
        kind=kind,
        new_address=new_address,
    )
    ctx.session.add(action)
    ctx.session.flush()
    return {
        "pending_action_id": action.action_id,
        "result": "NOT DONE YET. The customer now sees a Confirm button below your reply. "
        "Ask them to press it. Do not say the change has been made.",
    }


def request_cancellation(ctx: ToolContext, args: CancelArgs) -> dict:
    if not args.whole_order:
        return {
            "error": "Single items cannot be removed. Tell the customer they can cancel the whole "
            "order and place a new one, and ask whether they want that."
        }
    return _propose(ctx, args.order_id, "cancel_order")


def request_address_change(ctx: ToolContext, args: AddressArgs) -> dict:
    # The model once passed "Remove just the charger from ORD-1026" as an address.
    if re.search(r"ORD-", args.new_address, re.I) or not re.search(r"\d", args.new_address):
        return {
            "error": "That is not a full address with a number. If the customer gave no new "
            "address, they may want something else, so check the policies for it."
        }
    return _propose(ctx, args.order_id, "change_address", args.new_address)


@dataclass
class Tool:
    run: Callable[[ToolContext, BaseModel], dict]
    args: type[BaseModel]
    description: str

    @property
    def name(self) -> str:
        return self.run.__name__

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.args.model_json_schema(),
            },
        }


TOOLS = {
    t.name: t
    for t in [
        Tool(
            search_policies,
            PolicyArgs,
            "Search ShopEase policies and product FAQs: returns, refunds, shipping, warranty, "
            "cancellation, address changes, payments, pricing, support hours, product how-to.",
        ),
        Tool(
            list_my_orders,
            NoArgs,
            "List this customer's orders. Use when they mention an order without its number.",
        ),
        Tool(get_order_details, OrderArgs, "Status, tracking, dates and items of one order."),
        Tool(get_customer_details, NoArgs, "The signed-in customer's name and email."),
        Tool(search_products, ProductArgs, "Search the catalogue for products, prices and stock."),
        Tool(
            check_refund_eligibility,
            ReturnArgs,
            "Check whether the items in one specific order can be returned or refunded.",
        ),
        Tool(
            create_support_ticket,
            TicketArgs,
            "Create a ticket for a routine request, such as starting a return, or when the "
            "customer asks for a ticket.",
        ),
        Tool(
            escalate_to_human,
            TicketArgs,
            "Hand over to a person: damaged, faulty, wrong or missing items, complaints, legal "
            "matters, policy exceptions, disputed charges, or a request for a human.",
        ),
        Tool(get_ticket_status, TicketIdArgs, "Status of one support ticket."),
        Tool(
            list_my_tickets,
            NoArgs,
            "List this customer's tickets. Use when they give no ticket number.",
        ),
        Tool(
            request_cancellation,
            CancelArgs,
            "Propose cancelling a whole order. The customer must then press Confirm.",
        ),
        Tool(
            request_address_change,
            AddressArgs,
            "Propose a new delivery address for an order. The customer must then press Confirm.",
        ),
    ]
}


def run_tool(ctx: ToolContext, name: str, arguments: dict) -> dict:
    tool = TOOLS.get(name)
    if tool is None:
        return {"error": f"There is no tool called {name}."}
    try:
        args = tool.args.model_validate(arguments)
    except ValidationError as exc:
        problems = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()]
        return {"error": "Invalid arguments. " + "; ".join(problems)}
    with ctx.session.begin_nested():
        return tool.run(ctx, args)
