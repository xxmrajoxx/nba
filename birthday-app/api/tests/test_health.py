from fastapi.testclient import TestClient

from app import db
from app.main import app

client = TestClient(app)


def test_health_ok_when_database_is_up(monkeypatch):
    # During this test, replace database_is_up with a function that always
    # returns True, simulating a healthy database connection.
    monkeypatch.setattr(db, "database_is_up", lambda: True)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


def test_health_503_when_database_is_down(monkeypatch):
    # During this test, replace database_is_up with a function that always
    # returns False, simulating a database that is down.
    monkeypatch.setattr(db, "database_is_up", lambda: False)

    response = client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "error", "database": "down"}

