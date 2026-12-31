from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import get_session
from app.main import app


def client_using(session_factory):
    app.dependency_overrides[get_session] = session_factory
    return TestClient(app)


def teardown_function():
    app.dependency_overrides.clear()


def test_health_and_ready(session):
    client = client_using(lambda: session)
    assert client.get("/health").status_code == 200
    assert client.get("/health/ready").json() == {"status": "ready"}


def test_ready_reports_503_without_leaking_details():
    broken = create_engine(
        "postgresql+psycopg://nobody:secret@127.0.0.1:1/none", connect_args={"connect_timeout": 1}
    )
    with Session(broken) as dead:
        response = client_using(lambda: dead).get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {"detail": "database unavailable"}
