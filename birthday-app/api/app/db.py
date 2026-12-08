import os
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text

DEFAULT_DATABASE_URL = (
    "mssql+pyodbc://@localhost/nba?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes"
)


@lru_cache
def get_engine() -> Engine:
    url = os.getenv("BDAY_DATABASE_URL", DEFAULT_DATABASE_URL)
    return create_engine(url, pool_pre_ping=True)


def database_is_up() -> bool:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


def players_born_on(month: int, day: int) -> list[dict]:
    with get_engine().connect() as conn:
        result = conn.execute(
            text(
                "SELECT player_id, full_name, birthdate FROM dbo.player "
                "WHERE MONTH(birthdate) = :month AND DAY(birthdate) = :day "
                "ORDER BY full_name"
            ),
            {"month": month, "day": day},
        )
        return [dict(row) for row in result.mappings()]
