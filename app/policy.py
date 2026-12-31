"""ShopEase rules as code. The wording customers see lives in data/policies."""

from dataclasses import dataclass
from datetime import date, timedelta

from app.models import Order, OrderItem

RETURN_WINDOW_DAYS = 14
LAPTOP_RESTOCKING_PERCENT = 10


@dataclass
class ReturnVerdict:
    product: str
    verdict: str  # eligible | not_eligible | needs_information
    reason: str
    note: str = ""


def return_verdict(
    order: Order, item: OrderItem, today: date, opened: bool | None, used: bool | None
) -> ReturnVerdict:
    product = item.product
    if order.delivered_on is None:
        return ReturnVerdict(
            product.name, "not_eligible", f"The order is {order.status}, not delivered yet."
        )
    if product.return_rule == "final_sale":
        return ReturnVerdict(product.name, "not_eligible", "Final sale items cannot be returned.")
    age = (today - order.delivered_on).days
    if age > RETURN_WINDOW_DAYS:
        return ReturnVerdict(
            product.name,
            "not_eligible",
            f"Delivered {age} days ago; the return window is {RETURN_WINDOW_DAYS} days.",
        )
    if used:
        return ReturnVerdict(product.name, "not_eligible", "Used products cannot be returned.")
    if product.return_rule == "hygiene":
        if opened is None:
            return ReturnVerdict(
                product.name, "needs_information", "Ask whether the hygiene seal is still intact."
            )
        if opened:
            return ReturnVerdict(
                product.name,
                "not_eligible",
                "In-ear headphones cannot be returned once the hygiene seal is broken.",
            )
    last_day = order.delivered_on + timedelta(days=RETURN_WINDOW_DAYS)
    note = "Must be unused, with original packaging and all accessories."
    if product.category == "laptops" and opened is not False:
        note += (
            f" A {LAPTOP_RESTOCKING_PERCENT}% restocking fee applies if the box has been opened,"
            " unless the laptop is faulty."
        )
    return ReturnVerdict(
        product.name,
        "eligible",
        f"Delivered {age} days ago; the last day to request a return is {last_day.isoformat()}.",
        note,
    )


def change_blocker(order: Order, action: str) -> str | None:
    """Why an order cannot be cancelled or readdressed, or None if it can."""
    if order.status == "processing":
        return None
    verb = "cancelled" if action == "cancel_order" else "given a new address"
    if order.status == "cancelled":
        return "The order is already cancelled."
    return f"The order is {order.status}. Orders can only be {verb} while processing."
