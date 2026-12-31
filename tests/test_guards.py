import pytest

from app.guards import claims_ticket, is_stalling, must_escalate, unsupported_claims


@pytest.mark.parametrize(
    "message",
    [
        "I want to speak to a human",
        "Can you transfer me to someone from your team?",
        "get me your manager",
        "human",
        "My laptop arrived with a broken screen",
        "The air fryer I received is dented",
        "You sent me the wrong item",
        "my keyboard stopped working",
        "It\u2019s defective",
        "My lawyer will be in touch",
        "The charger caught fire",
        "you'll hear from my solicitor",
        "I want to make a complaint",
        "Tracking says delivered but I never got it",
        "It says delivered. I haven't received anything.",
    ],
)
def test_must_escalate(message):
    assert must_escalate(message)


@pytest.mark.parametrize(
    "message",
    [
        "Where is my order ORD-1024?",
        "What is your return policy?",
        "What happens if my laptop arrives damaged?",
        "What is the policy for a wrong item?",
        "How long does my warranty last?",
        "Can I speak to you about headphones?",
        "Please cancel my order",
        "Can I swap it for a different colour?",
        "When will my order be delivered?",
    ],
)
def test_ordinary_questions_do_not_escalate(message):
    assert must_escalate(message) is None


EVIDENCE = ['{"order_id": "ORD-1024", "unit_price": "$1799.00", "text": "within 14 days, 10% fee"}']


@pytest.mark.parametrize(
    "reply",
    [
        "Order ORD-1024 cost $1,799 and can be returned within 14 days, less a 10% fee.",
        "I can't promise a refund. A person decides that.",
        "Once your refund is approved, it goes to your card.",
        "Your order has not been cancelled yet.",
    ],
)
def test_supported_replies_pass(reply):
    assert unsupported_claims(reply, EVIDENCE, False) == []


@pytest.mark.parametrize(
    "reply",
    [
        "You can return it within 30 days.",
        "Your ticket is TKT-5555.",
        "That will be $20.",
        "There is a 15% fee.",
        "Your refund has been approved.",
        "You will receive a full refund.",
        "Your order has been cancelled.",
        "I've updated your address.",
        "Someone will contact you within 14 days.",
    ],
)
def test_invented_claims_are_caught(reply):
    assert unsupported_claims(reply, EVIDENCE, False)


def test_stalling_is_caught():
    assert is_stalling("I'll check the return policy for your keyboard. One moment please.")
    assert is_stalling("Would you like me to check the warranty policy?")
    assert not is_stalling("Your order is delayed. Would you like me to create a ticket?")


def test_ticket_claims():
    assert claims_ticket("I\u2019ve escalated this to a support agent.")
    assert claims_ticket("A ticket has been created for this issue.")
    assert not claims_ticket("I can create a ticket for you. Would you like that?")


def test_dates_and_ids_do_not_support_amounts():
    evidence = ["due 2026-12-30, 30 December, ORD-30"]
    assert unsupported_claims("You have 30 days.", evidence, False)
    assert not unsupported_claims("You have 30 days.", ["within 30 days"], False)
