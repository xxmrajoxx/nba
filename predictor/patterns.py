"""Historical patterns: in which situations do players score under their usual?

For every past game by a player who usually scores 5+, it compares his points with his
season average going into the game, then groups the games by situation (team form, the
opponent's defence, his role, rest...). The model learns these and more at once; this
table shows them one at a time, so you can see what the model is picking up on.
"""
import logging

import numpy as np
import pandas as pd

import data
import features
from paths import OUTPUT_DIR

logger = logging.getLogger(__name__)


def situations(df: pd.DataFrame) -> pd.DataFrame:
    s = pd.DataFrame(index=df.index)
    s["team_form"] = np.select([df["t_l10_win"] <= 0.4, df["t_l10_win"] >= 0.6], ["Losing", "Winning"], "Middling")
    # Opponent's defence against the rest of the league that season: best third, middle, worst third.
    third = df.groupby("season")["o_szn_def_rating"].transform(lambda x: pd.qcut(x, 3, labels=False, duplicates="drop"))
    s["opp_defence"] = third.map({0: "Strong defence", 1: "Average defence", 2: "Weak defence"})
    s["role"] = np.select([df["p_l10_minutes"] >= 28, df["p_l10_minutes"] >= 20], ["Starter (28+ min)", "Rotation (20-28)"],
                          "Bench (<20 min)")
    s["rest"] = np.where(df["t_b2b"] == 1, "Back-to-back", "Rested")
    s["venue"] = np.where(df["is_home"] == 1, "Home", "Away")
    s["streak"] = np.select([df["t_streak"] <= -3, df["t_streak"] >= 3], ["Losing streak 3+", "Winning streak 3+"], "Neither")
    s["minutes_trend"] = np.select([df["p_trend_minutes"] <= -3, df["p_trend_minutes"] >= 3],
                                   ["Minutes down 3+", "Minutes up 3+"], "Steady minutes")
    s["scoring_trend"] = np.select([df["p_trend_pts"] <= -3, df["p_trend_pts"] >= 3],
                                   ["Cold (last 5 down 3+)", "Hot (last 5 up 3+)"], "Steady scoring")
    s["favourite"] = np.select([df["t_l10_net_rating"] - df["o_l10_net_rating"] <= -5,
                                df["t_l10_net_rating"] - df["o_l10_net_rating"] >= 5],
                               ["Underdog (net rating 5+ worse)", "Favourite (5+ better)"], "Even")
    return s


def summarise(df: pd.DataFrame, by: list) -> pd.DataFrame:
    g = df.groupby(by, observed=True)
    out = g.agg(games=("under", "size"), under_rate=("under", "mean"),
                pts_vs_usual=("pts_diff", "mean"), pts_vs_usual_pct=("pts_ratio", "mean")).reset_index()
    out["lift"] = out["under_rate"] / df["under"].mean()
    return out[out["games"] >= 200]


def run() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    team, _ = features.build_team_features(data.team_games())
    players, _ = features.build_player_features(data.player_games(), team)
    df = players[(players["is_upcoming"] == 0) & (players["minutes"] > 0)
                 & (players["baseline_pts"] >= features.UNDER_MIN_BASELINE)
                 & (players["p_games_this_season"] >= 5)].copy()
    df["pts_diff"] = df["pts"] - df["baseline_pts"]
    df["pts_ratio"] = df["pts"] / df["baseline_pts"] - 1
    df = pd.concat([df, situations(df)], axis=1)

    singles = []
    for dim in ["team_form", "opp_defence", "role", "rest", "venue", "streak", "minutes_trend", "scoring_trend", "favourite"]:
        t = summarise(df, [dim]).rename(columns={dim: "group"})
        t.insert(0, "dimension", dim)
        singles.append(t)
    pd.concat(singles).to_csv(OUTPUT_DIR / "patterns_single.csv", index=False)
    summarise(df, ["team_form", "opp_defence"]).to_csv(OUTPUT_DIR / "patterns_form_defence.csv", index=False)
    summarise(df, ["team_form", "opp_defence", "role"]).to_csv(OUTPUT_DIR / "patterns_form_defence_role.csv", index=False)
    logger.info(f"patterns from {len(df):,} player games; overall under-performance rate {df['under'].mean():.1%}")
