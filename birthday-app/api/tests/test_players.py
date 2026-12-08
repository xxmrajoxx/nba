from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import app

client = TestClient(app)


def test_players_returns_players_born_on_that_day(monkeypatch):
    calls = []

    def fake_players_born_on(month, day):
        calls.append((month, day))
        return [{"player_id": 2544, "full_name": "LeBron James", "birthdate": date(1984, 12, 30)}]

    monkeypatch.setattr(db, "players_born_on", fake_players_born_on)

    response = client.get("/players?birthday=12-30")

    assert response.status_code == 200
    assert response.json() == [
        {"player_id": 2544, "full_name": "LeBron James", "birthdate": "1984-12-30"}
    ]
    assert calls == [(12, 30)]


def test_players_accepts_29_february(monkeypatch):
    monkeypatch.setattr(db, "players_born_on", lambda month, day: [])

    response = client.get("/players?birthday=02-29")

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("birthday", ["banana", "1230", "13-45", "02-30"])
def test_players_rejects_bad_birthday(birthday):
    response = client.get(f"/players?birthday={birthday}")

    assert response.status_code == 422


def test_players_requires_birthday():
    response = client.get("/players")

    assert response.status_code == 422
