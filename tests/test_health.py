from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.pool import NullPool

from app import database, main


def test_health_returns_ok():
    with TestClient(main.app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_database_health_returns_ok_when_query_succeeds(monkeypatch):
    engine = create_engine("sqlite://", poolclass=NullPool)
    monkeypatch.setattr(main, "get_engine", lambda: engine)

    with TestClient(main.app) as client:
        response = client.get("/health/db")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_database_health_returns_unavailable_when_connection_fails(monkeypatch):
    engine = create_engine("sqlite://")

    def fail_to_connect():
        raise OperationalError(None, None, RuntimeError("connection failed"))

    monkeypatch.setattr(engine, "connect", fail_to_connect)
    monkeypatch.setattr(main, "get_engine", lambda: engine)

    with TestClient(main.app) as client:
        response = client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_database_health_returns_unavailable_when_password_is_missing(monkeypatch):
    monkeypatch.delenv("MYSQL_PASSWORD", raising=False)
    monkeypatch.setattr(database, "dotenv_values", lambda *args, **kwargs: {})
    monkeypatch.setattr(main, "get_engine", database.get_engine.__wrapped__)

    with TestClient(main.app) as client:
        response = client.get("/health/db")

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
