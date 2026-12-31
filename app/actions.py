"""Apply a change the customer confirmed. No model is involved here."""

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Order, PendingAction
from app.policy import change_blocker
from app.tools import ToolContext, open_ticket


class ActionNotFound(Exception):
    pass


def resolve_action(
    session: Session, action_id: str, customer_id: str, confirm: bool, today: date
) -> tuple[PendingAction, str]:
    """Return the action and the message to show. The caller commits."""
    # Row locks make a double click, or two tabs, apply the change once.
    action = session.scalar(
        select(PendingAction)
        .where(PendingAction.action_id == action_id, PendingAction.customer_id == customer_id)
        .with_for_update()
    )
    if action is None or action.status != "pending":
        raise ActionNotFound
    if not confirm:
        action.status = "declined"
        return action, f"No problem. Nothing was changed on order {action.order_id}."

    order = session.scalar(select(Order).where(Order.order_id == action.order_id).with_for_update())
    if blocker := change_blocker(order, action.kind):
        action.status = "failed"
        return action, f"Sorry, that change is no longer possible. {blocker}"

    action.status = "confirmed"
    if action.kind == "change_address":
        order.shipping_address = action.new_address
        return action, f"Done. Order {order.order_id} will now be sent to {action.new_address}."

    order.status, order.tracking_status = "cancelled", "Cancelled before dispatch"
    ctx = ToolContext(session, customer_id, action.conversation_id, today)
    ticket = open_ticket(
        ctx, f"Process the refund for cancelled order {order.order_id}.", order.order_id, False
    )
    return action, (
        f"Order {order.order_id} is cancelled. Our support team will process the refund under "
        f"ticket {ticket['ticket_id']}."
    )
