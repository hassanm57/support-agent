from datetime import date

import pytest
from sqlalchemy import func, select

from app.actions import ActionNotFound, resolve_action
from app.models import Conversation, Order, PendingAction, Ticket
from app.policy import business_days_late
from app.tools import TOOLS, ToolContext, run_tool

TODAY = date(2026, 12, 31)


@pytest.fixture
def ctx_for(session):
    def make(customer_id):
        conversation = Conversation(customer_id=customer_id)
        session.add(conversation)
        session.flush()
        return ToolContext(session, customer_id, conversation.conversation_id, TODAY)

    return make


@pytest.mark.parametrize(
    "tool, extra",
    [
        ("get_order_details", {}),
        ("check_refund_eligibility", {}),
        ("request_cancellation", {"whole_order": True}),
        ("request_address_change", {"new_address": "1 Thief Street, Nowhere"}),
        ("escalate_to_human", {"summary": "please help me"}),
        ("create_support_ticket", {"summary": "please help me"}),
    ],
)
def test_other_customers_orders_look_missing(ctx_for, tool, extra):
    ctx = ctx_for("CUS-001")
    foreign = run_tool(ctx, tool, {"order_id": "ORD-1026", **extra})
    missing = run_tool(ctx, tool, {"order_id": "ORD-9999", **extra})
    assert list(foreign) == ["error"]
    assert foreign["error"].replace("ORD-1026", "X") == missing["error"].replace("ORD-9999", "X")


def test_other_customers_tickets_look_missing(ctx_for):
    assert "error" in run_tool(ctx_for("CUS-001"), "get_ticket_status", {"ticket_id": "TKT-1002"})


def test_lists_only_contain_own_records(ctx_for):
    ctx = ctx_for("CUS-001")
    orders = {o["order_id"] for o in run_tool(ctx, "list_my_orders", {})["orders"]}
    assert orders == {"ORD-1024", "ORD-1027", "ORD-1036"}
    tickets = {t["ticket_id"] for t in run_tool(ctx, "list_my_tickets", {})["tickets"]}
    assert tickets == {"TKT-1001"}


def test_no_tool_accepts_a_customer_id():
    for tool in TOOLS.values():
        assert "customer_id" not in tool.args.model_fields


def test_bad_arguments_are_reported_not_raised(ctx_for):
    ctx = ctx_for("CUS-001")
    assert "Invalid" in run_tool(ctx, "get_order_details", {"order_id": "1024"})["error"]
    sneaky = {"order_id": "ORD-1024", "customer_id": "CUS-002"}
    assert "Invalid" in run_tool(ctx, "get_order_details", sneaky)["error"]
    assert "no tool" in run_tool(ctx, "drop_tables", {})["error"]


@pytest.mark.parametrize(
    "customer, order, extra, verdicts",
    [
        ("CUS-002", "ORD-1028", {}, ["eligible"]),  # day 14
        ("CUS-004", "ORD-1029", {}, ["not_eligible"]),  # day 15
        ("CUS-002", "ORD-1025", {"used": True}, ["not_eligible"]),
        ("CUS-004", "ORD-1031", {}, ["needs_information"]),
        ("CUS-004", "ORD-1031", {"opened": True}, ["not_eligible"]),
        ("CUS-004", "ORD-1031", {"opened": False}, ["eligible"]),
        ("CUS-006", "ORD-1032", {}, ["eligible", "not_eligible"]),  # final sale sleeve
        ("CUS-001", "ORD-1024", {}, ["not_eligible"]),  # not delivered
    ],
)
def test_return_rules(ctx_for, customer, order, extra, verdicts):
    result = run_tool(ctx_for(customer), "check_refund_eligibility", {"order_id": order, **extra})
    assert [i["verdict"] for i in result["items"]] == verdicts


def test_product_search(ctx_for):
    ctx = ctx_for("CUS-001")
    names = [
        p["name"]
        for p in run_tool(
            ctx, "search_products", {"query": "wireless headphones", "in_stock_only": True}
        )["products"]
    ]
    assert names == ["Apple AirPods Pro", "Sony WH-1000XM5"]
    assert len(run_tool(ctx, "search_products", {"category": "laptops"})["products"]) == 2


def test_escalating_twice_reuses_the_ticket(ctx_for, session):
    ctx = ctx_for("CUS-005")
    first = run_tool(ctx, "create_support_ticket", {"summary": "Broken screen"})
    second = run_tool(
        ctx, "escalate_to_human", {"summary": "Broken screen", "order_id": "ORD-1030"}
    )
    assert first["ticket_id"] == second["ticket_id"]
    ticket = session.get(Ticket, first["ticket_id"])
    assert (ticket.escalated, ticket.priority, ticket.order_id) == (True, "high", "ORD-1030")


def propose(ctx, tool="request_cancellation", **extra):
    if tool == "request_cancellation":
        extra["whole_order"] = True
    return run_tool(ctx, tool, {"order_id": "ORD-1026", **extra})["pending_action_id"]


def test_cancellation_needs_confirmation(ctx_for, session):
    ctx = ctx_for("CUS-003")
    action_id = propose(ctx)
    order = session.get(Order, "ORD-1026")
    assert order.status == "processing"
    _, text = resolve_action(session, action_id, "CUS-003", True, TODAY)
    assert order.status == "cancelled"
    assert "TKT-" in text  # a person handles the refund
    with pytest.raises(ActionNotFound):
        resolve_action(session, action_id, "CUS-003", True, TODAY)


def test_declining_changes_nothing(ctx_for, session):
    action_id = propose(ctx_for("CUS-003"))
    resolve_action(session, action_id, "CUS-003", False, TODAY)
    assert session.get(Order, "ORD-1026").status == "processing"


def test_only_the_owner_can_confirm(ctx_for, session):
    action_id = propose(ctx_for("CUS-003"))
    with pytest.raises(ActionNotFound):
        resolve_action(session, action_id, "CUS-001", True, TODAY)


def test_confirming_after_dispatch_fails_safely(ctx_for, session):
    action_id = propose(
        ctx_for("CUS-003"), "request_address_change", new_address="5 New Road, Lakewood"
    )
    order = session.get(Order, "ORD-1026")
    order.status = "shipped"
    session.flush()
    action, _ = resolve_action(session, action_id, "CUS-003", True, TODAY)
    assert action.status == "failed"
    assert order.shipping_address == "88 Hill Street, Lakewood"


def test_new_proposal_replaces_the_old_one(ctx_for, session):
    ctx = ctx_for("CUS-003")
    propose(ctx)
    propose(ctx, "request_address_change", new_address="5 New Road, Lakewood")
    pending = select(func.count()).where(PendingAction.status == "pending")
    assert session.scalar(pending) == 1


@pytest.mark.parametrize("order", ["ORD-1033", "ORD-1032"])
def test_dispatched_orders_cannot_be_cancelled(ctx_for, order):
    result = run_tool(
        ctx_for("CUS-006"), "request_cancellation", {"order_id": order, "whole_order": True}
    )
    assert "only be cancelled while processing" in result["error"]


def test_very_late_orders_must_be_investigated(ctx_for):
    lost = run_tool(ctx_for("CUS-005"), "get_order_details", {"order_id": "ORD-1035"})
    assert "escalate_to_human" in lost["required_action"]
    late = run_tool(ctx_for("CUS-001"), "get_order_details", {"order_id": "ORD-1024"})
    assert late["days_late"] == 1 and "required_action" not in late


def test_business_days_skip_weekends():
    assert business_days_late(date(2026, 12, 18), date(2026, 12, 21)) == 1  # Friday to Monday
    assert business_days_late(date(2026, 12, 30), date(2026, 12, 30)) == 0


@pytest.mark.parametrize("text", ["Remove just the charger from ORD-1026", "somewhere else please"])
def test_only_real_addresses_are_proposed(ctx_for, text):
    arguments = {"order_id": "ORD-1026", "new_address": text}
    assert (
        "not a full address"
        in run_tool(ctx_for("CUS-003"), "request_address_change", arguments)["error"]
    )


@pytest.mark.parametrize(
    "customer, order, note",
    [
        ("CUS-004", "ORD-1037", "under warranty until 06 March 2028"),
        ("CUS-002", "ORD-1038", "warranty ended on 24 October 2026"),
    ],
)
def test_warranty_dates(ctx_for, customer, order, note):
    result = run_tool(ctx_for(customer), "get_order_details", {"order_id": order})
    assert result["items"][0]["warranty"].startswith(note)


def test_removing_one_item_does_not_cancel_the_order(ctx_for, session):
    result = run_tool(
        ctx_for("CUS-003"), "request_cancellation", {"order_id": "ORD-1026", "whole_order": False}
    )
    assert "Single items" in result["error"]
    assert not session.scalar(select(func.count()).select_from(PendingAction))
