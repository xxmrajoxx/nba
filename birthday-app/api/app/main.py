from typing import Annotated
from fastapi import FastAPI, Query, HTTPException
from fastapi.responses import JSONResponse
from datetime import date


from app import db

app = FastAPI()


@app.get("/health")
def health() -> JSONResponse:
    if db.database_is_up():
        return JSONResponse({"status": "ok", "database": "ok"})
    return JSONResponse({"status": "error", "database": "down"}, status_code=503)


def parse_birthday(birthday: str) -> tuple[int, int]:
    """Turn "MM-DD" into (month, day), or answer 422 if that day never exists."""
    try:
        parsed = date.fromisoformat(f"2000-{birthday}")
    except ValueError:
        raise HTTPException(
            status_code=422, detail="birthday must be a real day, e.g. 12-30"
        ) from None
    return parsed.month, parsed.day


@app.get("/players")
def players(birthday: Annotated[str, Query(pattern=r"^\d{2}-\d{2}$")]) -> list[dict]:
    month, day = parse_birthday(birthday)
    return db.players_born_on(month, day)
