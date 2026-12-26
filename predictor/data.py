"""Reads what the models need from the nba database, one tidy DataFrame per level.

The predictor never calls the NBA API: the pipeline in src/ loads SQL Server, and this reads it.
The only writes are the predictions themselves, to the separate `pred` schema (sql/04_predictor.sql).
"""
import os
import re
from functools import lru_cache
from pathlib import Path

import pandas as pd
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import Engine

SERVER = os.getenv("NBA_SQL_SERVER", "localhost")
DATABASE = os.getenv("NBA_SQL_DATABASE", "nba")
DRIVER = os.getenv("NBA_SQL_DRIVER", "ODBC Driver 17 for SQL Server")


@lru_cache
def engine() -> Engine:
    return create_engine(
        f"mssql+pyodbc://@{SERVER}/{DATABASE}?driver={DRIVER.replace(' ', '+')}&trusted_connection=yes"
    )


def read_sql(sql: str, params: dict | None = None) -> pd.DataFrame:
    with engine().connect() as conn:
        return pd.read_sql(text(sql), conn, params=params)


def team_games() -> pd.DataFrame:
    """One row per team per played game: box score, advanced and points-by-type."""
    df = read_sql("""
        SELECT t.team_id, t.game_id, t.season, t.season_type, t.game_date,
               t.team_abbreviation AS team, t.opponent_abbreviation AS opp, t.is_home, t.wl,
               t.pts, t.fgm, t.fga, t.fg3m, t.fg3a, t.ftm, t.fta, t.oreb, t.dreb, t.reb,
               t.ast, t.tov, t.stl, t.blk, t.pf, t.plus_minus,
               t.off_rating, t.def_rating, t.net_rating, t.pace, t.poss,
               t.efg_pct, t.ts_pct, t.oreb_pct, t.dreb_pct, t.tm_tov_pct,
               s.pts_2nd_chance, s.pts_paint, s.pts_fb, s.pts_off_tov,
               s.pct_fga_3pt, s.pct_pts_2pt_mr, s.pct_pts_ft, s.pct_ast_fgm
        FROM dbo.team_game_log AS t
        LEFT JOIN dbo.team_game_scoring AS s ON s.team_id = t.team_id AND s.game_id = t.game_id
        WHERE t.season_type IN ('Regular Season', 'Playoffs')
    """)
    df["game_date"] = pd.to_datetime(df["game_date"])
    df["is_home"] = df["is_home"].astype(int)
    df["win"] = (df["wl"] == "W").astype(int)
    df["fg2a"] = df["fga"] - df["fg3a"]
    return df.drop(columns="wl")


def schedule(start: str, end: str) -> pd.DataFrame:
    """Scheduled NBA games between two US dates (inclusive), one row per game."""
    df = read_sql("""
        SELECT s.game_id, s.season, s.game_date, s.game_datetime_est, s.game_status_text,
               s.home_team_id, s.home_team_tricode AS home, s.away_team_id, s.away_team_tricode AS away
        FROM dbo.schedule AS s
        WHERE s.game_date BETWEEN :start AND :end
          AND s.game_id LIKE '00[24]%'              -- regular season and playoffs only
          AND s.home_team_id IN (SELECT team_id FROM dbo.team)
          AND s.away_team_id IN (SELECT team_id FROM dbo.team)
        ORDER BY s.game_datetime_est
    """, {"start": start, "end": end})
    df["game_date"] = pd.to_datetime(df["game_date"])
    return df


def player_games() -> pd.DataFrame:
    """One row per player per played game: box score, advanced and share-of-team stats."""
    df = read_sql("""
        SELECT l.player_id, p.full_name AS player, p.position, l.game_id, l.season, l.season_type,
               l.game_date, l.team_id, l.team_abbreviation AS team, l.opponent_abbreviation AS opp,
               l.is_home, l.wl, l.minutes, l.pts, l.fgm, l.fga, l.fg3m, l.fg3a, l.ftm, l.fta,
               l.oreb, l.dreb, l.reb, l.ast, l.tov, l.stl, l.blk, l.pf, l.plus_minus,
               l.ts_pct, l.efg_pct, l.usg_pct, l.off_rating, l.def_rating, l.pie,
               u.pct_pts, u.pct_fga, u.pct_fga_3pt, u.pct_pts_paint, u.pct_ast_fgm
        FROM dbo.player_game_log AS l
        JOIN dbo.player AS p ON p.player_id = l.player_id
        LEFT JOIN dbo.player_game_usage AS u ON u.player_id = l.player_id AND u.game_id = l.game_id
        WHERE l.season_type IN ('Regular Season', 'Playoffs')
    """)
    df["game_date"] = pd.to_datetime(df["game_date"])
    df["is_home"] = df["is_home"].astype(int)
    return df


def active_players() -> pd.DataFrame:
    """Each active player's current team (kept up to date by the daily `players` job)."""
    return read_sql("""
        SELECT p.player_id, p.full_name AS player, p.position, p.team_id, t.abbreviation AS team
        FROM dbo.player AS p
        JOIN dbo.team AS t ON t.team_id = p.team_id
        WHERE p.is_active = 1
    """)


# ---------------------------------------------------------------- writing predictions (schema pred)

SCHEMA_SQL = Path(__file__).resolve().parent.parent / "sql" / "04_predictor.sql"


def ensure_schema() -> None:
    """Create the pred tables and views if they don't exist yet (sql/04_predictor.sql)."""
    batches = re.split(r"^\s*GO\s*$", SCHEMA_SQL.read_text(encoding="utf-8"), flags=re.MULTILINE)
    with engine().begin() as conn:
        for batch in batches:
            if batch.strip():
                conn.execute(text(batch))


def upsert(df: pd.DataFrame, table: str, keys: list, schema: str = "pred") -> int:
    """Insert new rows and update existing ones, matching on `keys` (same approach as src/db.py:
    bulk-load a staging copy, then one MERGE, in one transaction)."""
    if df.empty:
        return 0
    stage = f"{schema}_{table}"
    cols = list(df.columns)
    col_list = ", ".join(f"[{c}]" for c in cols)
    on = " AND ".join(f"t.[{k}] = s.[{k}]" for k in keys)
    sets = ", ".join(f"t.[{c}] = s.[{c}]" for c in cols if c not in keys)
    values = ", ".join(f"s.[{c}]" for c in cols)
    with engine().begin() as conn:
        conn.execute(text(f"DROP TABLE IF EXISTS stg.[{stage}]"))
        conn.execute(text(f"SELECT TOP 0 {col_list} INTO stg.[{stage}] FROM {schema}.[{table}]"))
        df.to_sql(stage, conn, schema="stg", if_exists="append", index=False, chunksize=5_000)
        conn.execute(text(f"""
            MERGE {schema}.[{table}] AS t USING stg.[{stage}] AS s ON {on}
            WHEN MATCHED THEN UPDATE SET {sets}, t.updated_at = SYSUTCDATETIME()
            WHEN NOT MATCHED BY TARGET THEN INSERT ({col_list}) VALUES ({values});
        """))
        conn.execute(text(f"DROP TABLE stg.[{stage}]"))
    return len(df)


def delete_games(table: str, game_ids: list, schema: str = "pred") -> None:
    """Remove a table's rows for these games, so a re-run replaces them (players who dropped out of
    the rotation since the last run don't linger)."""
    if not game_ids:
        return
    with engine().begin() as conn:
        conn.execute(text(f"DELETE FROM {schema}.[{table}] WHERE game_id IN :ids")
                     .bindparams(bindparam("ids", expanding=True)), {"ids": list(game_ids)})


def prediction_results() -> pd.DataFrame:
    """Every saved player prediction with what really happened (empty before the first run)."""
    return read_sql("SELECT * FROM pred.v_player_prediction_result")


def bet_results() -> pd.DataFrame:
    return read_sql("SELECT * FROM pred.v_bet_result")
