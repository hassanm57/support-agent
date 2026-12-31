import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.models import Base, Customer, Order, Ticket
from app.seed import seed
from app.seed_data import CUSTOMERS, ORDERS, TICKETS


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_migrations_match_models(engine):
    with engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []


def test_pgvector_is_enabled(session):
    assert session.scalar(text("SELECT '[1,0]'::vector <-> '[1,0]'::vector")) == 0


def test_seed_loads_everything(session):
    assert count(session, Customer) == len(CUSTOMERS)
    assert count(session, Order) == len(ORDERS)
    assert count(session, Ticket) == len(TICKETS)


def test_seeding_twice_changes_nothing(session):
    session.add(Customer(customer_id="CUS-999", name="Extra", email="extra@example.com"))
    session.flush()
    assert seed(session) is False
    assert count(session, Customer) == len(CUSTOMERS) + 1


def test_reset_restores_demo_data(session):
    session.add(Ticket(customer_id="CUS-001", issue="temporary"))
    session.flush()
    assert seed(session, reset=True) is True
    assert count(session, Ticket) == len(TICKETS)


def test_ticket_gets_generated_id_and_defaults(session):
    ticket = Ticket(customer_id="CUS-001", issue="Help")
    session.add(ticket)
    session.flush()
    assert int(ticket.ticket_id.removeprefix("TKT-")) >= 1101
    assert (ticket.status, ticket.priority, ticket.escalated) == ("open", "normal", False)


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE orders SET status = 'teleported' WHERE order_id = 'ORD-1024'",
        "UPDATE orders SET status = 'delivered' WHERE order_id = 'ORD-1024'",
        "UPDATE orders SET customer_id = 'CUS-404' WHERE order_id = 'ORD-1024'",
        "UPDATE products SET stock = -1 WHERE product_id = 'PRD-001'",
    ],
    ids=["unknown-status", "delivered-without-date", "unknown-customer", "negative-stock"],
)
def test_database_rejects_invalid_data(session, sql):
    with pytest.raises(IntegrityError):
        session.execute(text(sql))
