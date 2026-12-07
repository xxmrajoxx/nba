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
