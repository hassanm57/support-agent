import pytest
from conftest import FakeLLM
from fastapi.testclient import TestClient

from app.agent import SAFE_REPLY
from app.auth import limiter
from app.config import get_settings
from app.db import get_session
from app.llm import get_llm
from app.main import app
from app.models import Order, PolicyChunk
from app.search import search_chunks

SETTINGS = get_settings()


@pytest.fixture
def client(session):
    limiter.reset()
    app.dependency_overrides[get_session] = lambda: session
    scheme = "https" if SETTINGS.cookie_secure else "http"
    with TestClient(app, base_url=f"{scheme}://testserver") as c:
        yield c
    app.dependency_overrides.clear()


def sign_in(client, customer_id="CUS-001"):
    code = SETTINGS.access_code.get_secret_value()
    assert client.post("/api/login", json={"code": code}).status_code == 204
    assert client.post("/api/session", json={"customer_id": customer_id}).status_code == 204


def say(client, message, *script, conversation_id=None):
    llm = FakeLLM(*script)
    app.dependency_overrides[get_llm] = lambda: llm
    body = {"message": message, "conversation_id": conversation_id}
    response = client.post("/api/chat", json=body)
    assert response.status_code == 200, response.text
    return response.json(), llm


def test_everything_needs_signing_in(client):
    for path in ("customers", "me", "orders", "tickets", "conversations"):
        assert client.get(f"/api/{path}").status_code == 401
    for path in ("stats", "tickets", "conversations"):
        assert client.get(f"/api/admin/{path}").status_code == 401
    assert client.post("/api/login", json={"code": "wrong"}).status_code == 401
    client.cookies.set("sd_visitor", "forged")
    assert client.get("/api/orders").status_code == 401


def test_a_visitor_cookie_is_not_an_admin_cookie(client):
    sign_in(client)
    client.cookies.set("sd_admin", client.cookies["sd_visitor"])
    assert client.get("/api/admin/tickets").status_code == 401


def test_login_attempts_are_limited(client):
    codes = [client.post("/api/login", json={"code": "x"}).status_code for _ in range(16)]
    assert codes[-1] == 429


def test_order_question(client):
    sign_in(client)
    data, _ = say(
        client,
        "Where is ORD-1024?",
        ("get_order_details", {"order_id": "ORD-1024"}),
        "It is delayed. It was due on 30 December.",
    )
    assert data["message"]["content"].startswith("It is delayed")
    history = client.get(f"/api/conversations/{data['conversation_id']}").json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant"]


def test_history_is_sent_on_the_next_turn(client):
    sign_in(client)
    data, _ = say(client, "Hello there", "Hi, how can I help?")
    _, llm = say(client, "Thanks", "Any time.", conversation_id=data["conversation_id"])
    contents = [m["content"] for m in llm.requests[0]["messages"][1:]]
    assert contents == ["Hello there", "Hi, how can I help?", "Thanks"]


def test_history_includes_earlier_tool_calls(client):
    sign_in(client)
    data, _ = say(client, "My orders?", ("list_my_orders", {}), "You have three orders.")
    _, llm = say(client, "Thanks", "Any time.", conversation_id=data["conversation_id"])
    roles = [m["role"] for m in llm.requests[0]["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert "ORD-1024" in llm.requests[0]["messages"][3]["content"]


def test_conversations_are_private(client):
    sign_in(client)
    data, _ = say(client, "Hello", "Hi!")
    sign_in(client, "CUS-002")
    assert client.get(f"/api/conversations/{data['conversation_id']}").status_code == 404
    body = {"message": "hi", "conversation_id": data["conversation_id"]}
    assert client.post("/api/chat", json=body).status_code == 404
    feedback = client.post(f"/api/messages/{data['message']['id']}/feedback", json={"value": 1})
    assert feedback.status_code == 404


def test_rule_escalates_even_if_the_model_does_not(client):
    sign_in(client, "CUS-005")
    data, _ = say(client, "My laptop ORD-1030 arrived broken", "Have you tried restarting it?")
    ticket_id = data["message"]["ticket_id"]
    assert ticket_id in data["message"]["content"]
    ticket = next(t for t in client.get("/api/tickets").json() if t["ticket_id"] == ticket_id)
    assert ticket["escalated"] and ticket["order_id"] == "ORD-1030"


def test_model_outage_still_escalates_and_allows_tickets(client):
    sign_in(client)
    data, _ = say(client, "I want to talk to a human", ConnectionError("down"))
    assert "trouble" in data["message"]["content"]
    assert data["message"]["ticket_id"]
    created = client.post("/api/tickets", json={"summary": "The chat is not working"})
    assert created.status_code == 201


def test_invented_facts_are_retried_then_replaced(client):
    sign_in(client)
    data, _ = say(
        client,
        "Return policy?",
        "You have 30 days.",
        ("search_policies", {"query": "return window"}),
        "You have 14 days.",
    )
    assert data["message"]["content"] == "You have 14 days."
    data, _ = say(client, "Return policy?", "You have 30 days.", "You have 45 days.")
    assert data["message"]["content"] == SAFE_REPLY


def test_cancel_and_confirm(client, session):
    sign_in(client, "CUS-003")
    data, _ = say(
        client,
        "Cancel ORD-1026",
        ("request_cancellation", {"order_id": "ORD-1026", "whole_order": True}),
        "Please press Confirm to cancel it.",
    )
    action = data["pending_action"]
    assert session.get(Order, "ORD-1026").status == "processing"
    done = client.post(f"/api/actions/{action['action_id']}", json={"confirm": True}).json()
    assert done["status"] == "confirmed"
    assert session.get(Order, "ORD-1026").status == "cancelled"
    again = client.post(f"/api/actions/{action['action_id']}", json={"confirm": True})
    assert again.status_code == 404


def test_runaway_tool_loop_stops(client):
    sign_in(client)
    loop = [("list_my_orders", {})] * SETTINGS.agent_max_steps
    data, llm = say(client, "hm", *loop, "You have 3 orders.")
    assert data["message"]["content"] == "You have 3 orders."
    assert llm.requests[-1]["tools"] is None


def test_admin_can_answer_a_ticket(client):
    code = SETTINGS.admin_password.get_secret_value()
    assert client.post("/api/admin/login", json={"code": code}).status_code == 204
    sent = client.post("/api/admin/tickets/TKT-1001/messages", json={"body": "On its way."})
    assert sent.json()["status"] == "pending"
    assert (
        client.patch("/api/admin/tickets/TKT-1001", json={"status": "resolved"}).status_code == 204
    )
    sign_in(client)
    ticket = client.get("/api/tickets").json()[0]
    assert (ticket["status"], ticket["replies_from_support"]) == ("resolved", ["On its way."])
    say(client, "Hello", "Hi!")
    assert client.get("/api/admin/stats").json()["replies"] >= 1


@pytest.mark.parametrize("mode", ["vector", "hybrid"])
def test_search_never_returns_archived_policies(engine, session, mode):
    assert session.get(PolicyChunk, "returns-2024-archived#full-document")
    chunks = search_chunks(session, "return window days of delivery", mode, 20)
    assert "returns#full-document" in [c.chunk_id for c in chunks]
    assert all(c.status == "current" for c in chunks)
    assert search_chunks(session, "'; & | ! :*", mode, 3)  # odd input is harmless


def test_a_made_up_ticket_is_caught(client):
    sign_in(client)
    data, llm = say(
        client,
        "Where is my stuff",
        "I've escalated this for you.",
        ("escalate_to_human", {"summary": "Customer cannot find the parcel"}),
        "Passed on.",
    )
    assert data["message"]["ticket_id"] in data["message"]["content"]


def test_model_always_sees_orders_and_policies(client):
    sign_in(client)
    _, llm = say(client, "What is the return window for products?", "14 days.")
    system = llm.requests[0]["messages"][0]["content"]
    assert "ORD-1024" in system and "within 14 days of delivery" in system
    assert "ORD-1026" not in system  # someone else's order


def test_model_is_told_when_an_order_is_not_theirs(client):
    sign_in(client)
    _, llm = say(client, "Where is ORD-1026 going?", "I can't find that order.")
    system = llm.requests[0]["messages"][0]["content"]
    assert "Not on this customer's account: ORD-1026" in system
    assert "Hill Street" not in system
