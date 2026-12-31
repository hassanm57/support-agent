"""Load the demo data.

python -m app.seed          seeds an empty database, otherwise does nothing
python -m app.seed --reset  deletes ALL rows and reloads the demo data
"""

import argparse
from datetime import UTC, date, datetime, time
from decimal import Decimal

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.db import get_engine
from app.models import Base, Customer, Order, OrderItem, Product, Ticket, TicketMessage
from app.seed_data import CUSTOMERS, ORDERS, PRODUCTS, TICKETS


def _at_noon(day: date) -> datetime:
    return datetime.combine(day, time(12), tzinfo=UTC)


def seed(session: Session, reset: bool = False) -> bool:
    """Return True if data was loaded. The caller commits."""
    if reset:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name != "policy_chunks")
        session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))
        session.execute(text("ALTER SEQUENCE ticket_number_seq RESTART"))
    elif session.scalar(select(func.count()).select_from(Customer)):
        return False

    session.add_all(Customer(customer_id=i, name=n, email=e) for i, n, e in CUSTOMERS)
    session.add_all(
        Product(
            product_id=i,
            name=n,
            category=c,
            description=d,
            price=Decimal(p),
            stock=s,
            warranty_months=w,
            return_rule=r,
        )
        for i, n, c, d, p, s, w, r in PRODUCTS
    )
    session.flush()
    for oid, cid, status, tracking, address, ordered, expected, delivered, items in ORDERS:
        session.add(
            Order(
                order_id=oid,
                customer_id=cid,
                status=status,
                tracking_status=tracking,
                shipping_address=address,
                ordered_on=ordered,
                expected_delivery=expected,
                delivered_on=delivered,
                items=[
                    OrderItem(product_id=p, quantity=q, unit_price=Decimal(u)) for p, q, u in items
                ],
            )
        )
    session.flush()
    for tid, cid, oid, issue, status, priority, escalated, created, messages in TICKETS:
        session.add(
            Ticket(
                ticket_id=tid,
                customer_id=cid,
                order_id=oid,
                issue=issue,
                status=status,
                priority=priority,
                escalated=escalated,
                created_at=_at_noon(created),
                messages=[
                    TicketMessage(author=a, body=b, created_at=_at_noon(created))
                    for a, b in messages
                ],
            )
        )
    session.flush()
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Load the SupportDesk demo data.")
    parser.add_argument("--reset", action="store_true", help="delete ALL rows first")
    args = parser.parse_args()
    with Session(get_engine()) as session, session.begin():
        loaded = seed(session, reset=args.reset)
    print("Demo data loaded." if loaded else "Database already has data; nothing changed.")


if __name__ == "__main__":
    main()
