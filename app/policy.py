"""ShopEase rules as code. The wording customers see lives in data/policies."""

import calendar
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


def warranty_note(order: Order, item: OrderItem, today: date) -> str | None:
    """Worked out here because the model is unreliable at date arithmetic."""
    if order.delivered_on is None:
        return None
    months = item.product.warranty_months
    years, month = divmod(order.delivered_on.month - 1 + months, 12)
    year = order.delivered_on.year + years
    last_day_of_month = calendar.monthrange(year, month + 1)[1]
    end = date(year, month + 1, min(order.delivered_on.day, last_day_of_month))
    state = "under warranty until" if today <= end else "warranty ended on"
    return f"{state} {end:%d %B %Y} ({months} months from delivery)"


LOST_AFTER_BUSINESS_DAYS = 5


def business_days_late(expected: date, today: date) -> int:
    """Weekdays since the expected date. Public holidays are not taken into account."""
    days = max((today - expected).days, 0)
    return sum((expected + timedelta(days=n)).weekday() < 5 for n in range(1, days + 1))


def lateness(order: Order, today: date) -> dict:
    """Facts about a late order, worded so the model cannot present the old date as a promise."""
    if order.status not in ("delayed", "shipped") or order.expected_delivery >= today:
        return {}
    facts = {
        "days_late": (today - order.expected_delivery).days,
        "delivery_note": f"Was due {order.expected_delivery:%d %B}. No new date is known.",
    }
    if business_days_late(order.expected_delivery, today) > LOST_AFTER_BUSINESS_DAYS:
        facts["required_action"] = (
            f"More than {LOST_AFTER_BUSINESS_DAYS} business days late, so our team must open a "
            "lost parcel investigation. Call escalate_to_human for this order if the customer is "
            "asking about it."
        )
    return facts


def change_blocker(order: Order, action: str) -> str | None:
    """Why an order cannot be cancelled or readdressed, or None if it can."""
    if order.status == "processing":
        return None
    verb = "cancelled" if action == "cancel_order" else "given a new address"
    if order.status == "cancelled":
        return "The order is already cancelled."
    return f"The order is {order.status}. Orders can only be {verb} while processing."
