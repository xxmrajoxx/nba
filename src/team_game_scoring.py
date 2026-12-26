"""Team points-by-type and shot mix per game: second-chance, paint, fast-break and
points off turnovers (the API's "Misc" stat set), and the 2pt/3pt/mid-range/free-throw
split of shots and points (the "Scoring" stat set). Used by the predictor models."""
import logging

import pandas as pd

import config
import db
from team_game_logs import KEY_COLUMNS, get_league_team_logs

logger = logging.getLogger(__name__)

MISC_COLUMNS = [
    "PTS_OFF_TOV", "PTS_2ND_CHANCE", "PTS_FB", "PTS_PAINT",
    "OPP_PTS_OFF_TOV", "OPP_PTS_2ND_CHANCE", "OPP_PTS_FB", "OPP_PTS_PAINT",
]
SCORING_COLUMNS = [
    "PCT_FGA_2PT", "PCT_FGA_3PT", "PCT_PTS_2PT", "PCT_PTS_2PT_MR", "PCT_PTS_3PT",
    "PCT_PTS_FB", "PCT_PTS_FT", "PCT_PTS_OFF_TOV", "PCT_PTS_PAINT",
    "PCT_AST_2PM", "PCT_UAST_2PM", "PCT_AST_3PM", "PCT_UAST_3PM",
    "PCT_AST_FGM", "PCT_UAST_FGM",
]
OUTPUT_COLUMNS = [c.lower() for c in KEY_COLUMNS + MISC_COLUMNS + SCORING_COLUMNS]


def build_scoring_df(season: str, season_type: str) -> pd.DataFrame:
    misc = get_league_team_logs(season, season_type, "Misc")
    if misc.empty:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    scoring = get_league_team_logs(season, season_type, "Scoring")

    df = misc[KEY_COLUMNS + MISC_COLUMNS].merge(
        scoring[KEY_COLUMNS + SCORING_COLUMNS], on=KEY_COLUMNS, how="left"
    )
    df.columns = df.columns.str.lower()
    return df[OUTPUT_COLUMNS]


def run(seasons: list) -> int:
    total = 0
    for season in seasons:
        for season_type in config.SEASON_TYPES:
            df = build_scoring_df(season, season_type)
            logger.info(f"{season} {season_type}: {len(df)} team scoring rows")
            total += db.upsert(df, "team_game_scoring", keys=["team_id", "game_id"])
    return total
