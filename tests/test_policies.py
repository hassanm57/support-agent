"""The policies and the seed data must agree, or eval labels would be wrong."""

import re
from datetime import date
from pathlib import Path

import pytest
import yaml

from app.config import Settings
from app.seed_data import ORDERS, PRODUCTS, TICKETS

POLICY_DIR = Path(__file__).parent.parent / "data" / "policies"
TODAY = date(2026, 12, 31)


def load(path):
    _, meta, body = path.read_text(encoding="utf-8").split("---\n", 2)
    return yaml.safe_load(meta), body


POLICIES = {p.stem: load(p) for p in POLICY_DIR.glob("*.md")}
DELIVERED = {o[0]: o[7] for o in ORDERS}


def test_there_are_fifteen_policies():
    assert len(POLICIES) == 15


@pytest.mark.parametrize("name", sorted(POLICIES))
def test_metadata_is_complete(name):
    meta, body = POLICIES[name]
    assert meta["id"] == name
    assert meta["status"] in {"current", "archived"}
    assert isinstance(meta["effective"], date)
    assert f"# {meta['title']}\n" in body


def test_only_the_old_returns_policy_is_archived():
    archived = [n for n, (meta, _) in POLICIES.items() if meta["status"] == "archived"]
    assert archived == ["returns-2024-archived"]


def test_warranty_table_matches_products():
    rows = re.findall(r"\| (\w+) \| (\d+) months \|", POLICIES["warranty"][1])
    documented = {category.lower(): int(months) for category, months in rows}
    assert {(p[2], p[6]) for p in PRODUCTS} == set(documented.items())


def test_orders_sit_on_the_return_window_boundary():
    assert "within 14 days of delivery" in POLICIES["returns"][1]
    ages = {oid: (TODAY - DELIVERED[oid]).days for oid in ("ORD-1027", "ORD-1028", "ORD-1029")}
    assert ages == {"ORD-1027": 20, "ORD-1028": 14, "ORD-1029": 15}


def test_default_demo_date_matches_seed_data():
    assert Settings.model_fields["demo_today"].default == TODAY


def test_seed_dates_are_consistent():
    for oid, _, _, _, _, ordered, expected, delivered, _ in ORDERS:
        assert ordered <= TODAY and ordered <= expected, oid
        assert delivered is None or ordered <= delivered <= TODAY, oid


def test_tickets_belong_to_the_order_owner():
    owners = {o[0]: o[1] for o in ORDERS}
    for ticket_id, customer_id, order_id, *_ in TICKETS:
        assert order_id is None or owners[order_id] == customer_id, ticket_id
