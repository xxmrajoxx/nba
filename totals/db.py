"""The only file that talks to SQL Server. Reads `dbo` (loaded by src/), writes only to `tot`."""
import os
import re
from functools import lru_cache

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from paths import SCHEMA_SQL

SERVER = os.getenv("NBA_SQL_SERVER", "localhost")
DATABASE = os.getenv("NBA_SQL_DATABASE", "nba")
DRIVER = os.getenv("NBA_SQL_DRIVER", "ODBC Driver 17 for SQL Server")


@lru_cache
def engine() -> Engine:
    return create_engine(
        f"mssql+pyodbc://@{SERVER}/{DATABASE}?driver={DRIVER.replace(' ', '+')}&trusted_connection=yes",
        fast_executemany=True)


def read_sql(sql: str, params: dict | None = None) -> pd.DataFrame:
    with engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def ensure_schema() -> None:
    """Create the tot tables and views if they don't exist yet (sql/05_totals.sql)."""
    batches = re.split(r"^\s*GO\s*$", SCHEMA_SQL.read_text(encoding="utf-8"), flags=re.MULTILINE)
    with engine().begin() as conn:
        for batch in batches:
            if batch.strip():
                conn.execute(text(batch))


def upsert(df: pd.DataFrame, table: str, keys: list, extra_condition: str = "") -> int:
    """Insert new rows, update existing ones (staging copy, then one MERGE, in one transaction).
    `extra_condition` limits which existing rows may be updated."""
    if df.empty:
        return 0
    df = df.drop_duplicates(keys, keep="last")
    stage, cols = f"tot_{table}", list(df.columns)
    col_list = ", ".join(f"[{c}]" for c in cols)
    on = " AND ".join(f"t.[{k}] = s.[{k}]" for k in keys)
    sets = ", ".join(f"t.[{c}] = s.[{c}]" for c in cols if c not in keys)
    values = ", ".join(f"s.[{c}]" for c in cols)
    with engine().begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS stg.[{stage}]"))
        conn.execute(text(f"SELECT TOP 0 {col_list} INTO stg.[{stage}] FROM tot.[{table}]"))
        df.to_sql(stage, conn, schema="stg", if_exists="append", index=False, chunksize=5_000)
        matched = (f"WHEN MATCHED {extra_condition} THEN UPDATE SET {sets}, t.updated_at = SYSUTCDATETIME()"
                   if sets else "")
        conn.execute(text(f"""
            MERGE tot.[{table}] AS t USING stg.[{stage}] AS s ON {on}
            {matched}
            WHEN NOT MATCHED BY TARGET THEN INSERT ({col_list}) VALUES ({values});
        """))
        conn.execute(text(f"DROP TABLE stg.[{stage}]"))
    return len(df)
