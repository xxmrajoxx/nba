"""Predicts the upcoming games with the saved models and writes the files the app reads,
plus the pred.* tables in SQL Server.

Step 1, teams: for each game, each team's points, shots by type, rebounds, second chances,
pace and its chance of winning.
Step 2, players: for every rotation player in those games
    A. expected points (stacked ensemble of five models) and the range (10th to 90th percentile)
    B. expected shortfall: how far under his usual the model expects him to be
    C. the chance of scoring under his usual, under 80% of it, and under any line (the points grid)
and a ranking of who is most likely to under-perform, with the reasons.
"""
import json
import logging
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import xgboost as xgb

import data
import features
import player_models
from labels import feature_label, format_value
from paths import MODEL_DIR, OUTPUT_DIR

logger = logging.getLogger(__name__)

# Flag a player as a likely under-performer at this chance or above. About 1 player-game in 3
# is an under-performance (under 80% of his usual), so 50% is a strong warning.
RISK_HIGH = 0.50
RISK_ELEVATED = 0.42
# A rotation player: plays at least this many minutes on average over his last 10 games.
ROTATION_MINUTES = 12
MANUAL_OUT = OUTPUT_DIR / "manual_out.json"   # written by the app's "who's out" box
MY_LINES = OUTPUT_DIR / "my_lines.csv"        # written by the app's "My lines" page

# Columns of pred.player_game_features and the feature each one comes from.
SQL_FEATURES = {
    "pts_last3": "p_l3_pts", "pts_last5": "p_l5_pts", "pts_last10": "p_l10_pts", "pts_last20": "p_l20_pts",
    "pts_season": "p_szn_pts", "pts_weighted": "p_ewm_pts", "pts_last_season": "p_prev_szn_pts",
    "pts_swing_last10": "p_l10_std_pts", "fg_pct_last10": "p_l10_fg_pct", "usage_season": "p_szn_usg_pct",
    "minutes_last5": "p_l5_minutes", "minutes_season": "p_szn_minutes",
    "opp_def_rating_last10": "o_l10_def_rating", "opp_def_rating_season": "o_szn_def_rating",
    "opp_pts_allowed_last10": "o_l10_against_pts", "opp_steals_last10": "o_l10_stl",
    "opp_blocks_last10": "o_l10_blk", "opp_pace_last10": "o_l10_pace",
    "team_off_rating_last10": "t_l10_off_rating", "team_net_rating_last10": "t_l10_net_rating",
    "team_win_pct_last10": "t_l10_win", "team_streak": "t_streak",
    "is_home": "is_home", "team_rest_days": "t_rest_days", "team_back_to_back": "t_b2b", "net_rating_gap": "d_net",
    "h2h_games": "p_h2h_games", "h2h_pts": "p_h2h_pts", "h2h_pts_vs_usual": "p_h2h_resid",
    "team_games_missed": "p_team_games_missed", "rotation_minutes_change": "p_rotation_change",
    "teammates_out": "t_out_n", "teammates_out_pts": "t_out_pts", "teammates_newly_out_pts": "t_out_new_pts",
    "position_group": "pos_group", "opp_vs_position_ratio_last10": "o_pos_l10_ratio",
    "opp_vs_position_ratio_season": "o_pos_szn_ratio", "opp_suppression_ratio_last10": "o_supp_l10_ratio",
    "opp_suppression_pts_season": "o_supp_szn_diff", "his_pts_vs_usual_last10": "p_l10_resid",
}


def us_today() -> date:
    return datetime.now(ZoneInfo("America/New_York")).date()


def load(name: str, kind: str):
    model = xgb.XGBRegressor() if kind == "reg" else xgb.XGBClassifier()
    model.load_model(MODEL_DIR / f"{name}.json")
    return model


def manual_out() -> set:
    """Players marked out in the app (kept for a day, then ignored)."""
    if not MANUAL_OUT.exists():
        return set()
    saved = json.loads(MANUAL_OUT.read_text())
    if date.fromisoformat(saved.get("date", "2000-01-01")) < us_today() - timedelta(days=1):
        return set()
    return {int(i) for i in saved.get("player_ids", [])}


def upcoming_games(start: date, days: int) -> pd.DataFrame:
    games = data.schedule(str(start), str(start + timedelta(days=days - 1)))
    if games.empty:
        # Nothing in the window (All-Star break, off-season): take the next day that has games.
        later = data.schedule(str(start), str(start + timedelta(days=60)))
        if not later.empty:
            first = later["game_date"].min()
            games = later[later["game_date"] == first]
    return games[~games["game_status_text"].fillna("").str.startswith("Final")]


def league_table(team_games: pd.DataFrame) -> pd.DataFrame:
    """This season's standings and ratings, with ranks (1 = best)."""
    season = team_games["season"].max()
    t = team_games[(team_games["season"] == season) & (team_games["season_type"] == "Regular Season")]
    table = t.groupby(["team_id", "team"]).agg(
        games=("win", "size"), wins=("win", "sum"), pts=("pts", "mean"), off_rating=("off_rating", "mean"),
        def_rating=("def_rating", "mean"), net_rating=("net_rating", "mean"), pace=("pace", "mean")).reset_index()
    table["losses"] = table["games"] - table["wins"]
    table["win_pct"] = table["wins"] / table["games"]

    def records(g: pd.DataFrame) -> pd.Series:
        g = g.sort_values("game_date")
        home, away, last10 = g[g["is_home"] == 1], g[g["is_home"] == 0], g.tail(10)
        # Current streak: how many results in a row match the latest one.
        results = g["win"].to_numpy()[::-1]
        run = next((i for i, r in enumerate(results) if r != results[0]), len(results))
        return pd.Series({
            "home_record": f"{home['win'].sum()}-{len(home) - home['win'].sum()}",
            "away_record": f"{away['win'].sum()}-{len(away) - away['win'].sum()}",
            "last10_record": f"{last10['win'].sum()}-{len(last10) - last10['win'].sum()}",
            "streak": f"{'W' if results[0] == 1 else 'L'}{run}",
        })

    table = table.merge(t.groupby("team_id")[["game_date", "is_home", "win"]].apply(records).reset_index(),
                        on="team_id", how="left")
    table["off_rank"] = table["off_rating"].rank(ascending=False, method="min").astype(int)
    table["def_rank"] = table["def_rating"].rank(ascending=True, method="min").astype(int)
    table["net_rank"] = table["net_rating"].rank(ascending=False, method="min").astype(int)
    table["pace_rank"] = table["pace"].rank(ascending=False, method="min").astype(int)
    return table.sort_values("net_rank")


def predict_teams(team: pd.DataFrame, cols: list, games: pd.DataFrame, table: pd.DataFrame) -> pd.DataFrame:
    rows = team[team["is_upcoming"] == 1].copy()
    X = rows[cols]
    for target in features.TEAM_TARGETS:
        rows[f"pred_{target}"] = load(f"team_{target}", "reg").predict(X)
    rows["raw_win_prob"] = load("team_win", "clf").predict_proba(X)[:, 1]
    # Each game is predicted from both sides; average them so the two chances add up to 100%.
    opp = rows[["game_id", "team_id", "raw_win_prob", "pred_pts"]].rename(
        columns={"team_id": "opp_team_id", "raw_win_prob": "opp_raw_win_prob", "pred_pts": "opp_pred_pts"})
    rows = rows.merge(opp, on=["game_id", "opp_team_id"], how="left")
    rows["win_prob"] = (rows["raw_win_prob"] + 1 - rows["opp_raw_win_prob"]) / 2
    rows["pred_margin"] = rows["pred_pts"] - rows["opp_pred_pts"]

    ranks = table[["team_id", "wins", "losses", "off_rank", "def_rank", "net_rank", "pace_rank"]]
    rows = rows.merge(ranks, on="team_id", how="left")
    rows = rows.merge(ranks.add_prefix("opp_"), on="opp_team_id", how="left")
    rows = rows.merge(games[["game_id", "game_datetime_est"]], on="game_id", how="left")
    rows["scenario"] = [scenario(r) for r in rows.itertuples()]
    keep = (["game_id", "game_date", "game_datetime_est", "team_id", "team", "opp_team_id", "opp", "is_home",
             "win_prob", "pred_margin", "scenario", "wins", "losses", "off_rank", "def_rank", "net_rank",
             "pace_rank", "opp_wins", "opp_losses", "opp_def_rank", "opp_off_rank", "opp_net_rank"]
            + [f"pred_{t}" for t in features.TEAM_TARGETS]
            + ["t_l10_win", "t_streak", "t_l10_pts", "t_l10_off_rating", "t_l10_def_rating", "t_l10_net_rating",
               "t_l10_pace", "t_rest_days", "t_b2b", "o_l10_def_rating", "o_l10_against_pts"])
    return rows[keep]


def form_label(win_share) -> str:
    if win_share != win_share:
        return "Unknown form"
    return "Losing" if win_share <= 0.4 else "Winning" if win_share >= 0.6 else "Middling"


def defence_label(rank) -> str:
    if rank != rank:
        return "Unknown defence"
    return "strong defence" if rank <= 10 else "weak defence" if rank >= 21 else "average defence"


def scenario(r) -> str:
    return f"{form_label(r.t_l10_win)} team vs {defence_label(r.opp_def_rank)}"


def _ok(x) -> bool:
    return x == x and x is not None


def reason_tags(r, opp_def_rank) -> list:
    """Simple, readable warning signs shown next to the model's own reasons."""
    tags = []
    if _ok(r.p_trend_minutes) and r.p_trend_minutes <= -3:
        tags.append(f"Minutes down ({r.p_l5_minutes:.0f} last 5 vs {r.p_szn_minutes:.0f})")
    if _ok(r.p_rotation_change) and r.p_rotation_change <= -4:
        tags.append("Rotation role shrinking")
    if _ok(r.p_trend_pts) and r.p_trend_pts <= -3:
        tags.append(f"Scoring down ({r.p_l5_pts:.1f} last 5 vs {r.p_szn_pts:.1f})")
    if _ok(r.p_l5_ts_pct) and _ok(r.p_szn_ts_pct) and (r.p_l5_ts_pct - r.p_szn_ts_pct) <= -0.05:
        tags.append(f"Shooting cold (TS {r.p_l5_ts_pct:.0%} vs {r.p_szn_ts_pct:.0%})")
    if _ok(r.p_trend_usg_pct) and r.p_trend_usg_pct <= -0.03:
        tags.append("Usage down")
    if _ok(opp_def_rank) and opp_def_rank <= 8:
        tags.append(f"Opponent defence #{int(opp_def_rank)}")
    if _ok(r.o_pos_l10_ratio) and r.o_pos_l10_ratio <= 0.9:
        pos = {"G": "guards", "F": "forwards", "C": "centers"}.get(r.pos_group, "his position")
        tags.append(f"Opponent holds {pos} to {r.o_pos_l10_ratio:.0%} of usual")
    if _ok(r.p_h2h_games) and r.p_h2h_games >= 3 and _ok(r.p_h2h_resid) and r.p_h2h_resid <= -3:
        tags.append(f"Struggles vs {r.opp} ({r.p_h2h_resid:+.1f} pts in {int(r.p_h2h_games)} games)")
    if r.t_b2b == 1:
        tags.append("Back-to-back")
    if _ok(r.abs_d_net) and r.abs_d_net >= 12:
        tags.append("Possible blowout")
    if _ok(r.p_team_games_missed) and r.p_team_games_missed >= 1:
        tags.append(f"Missed team's last {int(r.p_team_games_missed)}")
    if r.t_out_pts >= 15:
        tags.append(f"Teammates out: {r.t_out_pts:.0f} pts a game (upside)")
    return tags


def model_reasons(model, X: pd.DataFrame, top: int = 3) -> list:
    """The features pushing each prediction most towards 'under-performs' (SHAP values,
    which XGBoost computes itself: each feature's share of the prediction)."""
    contribs = model.get_booster().predict(xgb.DMatrix(X), pred_contribs=True)[:, :-1]
    cols = X.columns
    out = []
    for i, row in enumerate(contribs):
        idx = np.argsort(row)[::-1][:top]
        out.append("; ".join(f"{feature_label(cols[j])}: {format_value(cols[j], X.iat[i, j])}"
                             for j in idx if row[j] > 0.02))
    return out


def predict_players(players: pd.DataFrame, cols: list, teams_out: pd.DataFrame,
                    marked_out: set) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Returns the player predictions, each player's points grid (P under 0.5 ... 70.5) and
    the features saved to SQL."""
    rows = players[players["is_upcoming"] == 1].copy()
    rows = rows[(rows["p_l10_minutes"] >= ROTATION_MINUTES) & (rows["p_games_this_season"] >= 3)]
    if rows.empty:
        return rows, pd.DataFrame(), pd.DataFrame()
    rows = rows.reset_index(drop=True)
    X = rows[cols]
    for target in [t for t in features.PLAYER_TARGETS if t != "pts"]:
        rows[f"pred_{target}"] = load(f"player_{target}", "reg").predict(X)

    ens = player_models.PointsEnsemble.load(MODEL_DIR)
    base = ens.base_predict(rows)
    for name in player_models.BASE_MODELS:
        rows[f"pts_{name}"] = base[name].to_numpy()
    mu = ens.mean(rows, base)
    grid = ens.grid(rows, mu)
    rows["pred_pts"] = mu                                    # A. expected points
    rows["exp_shortfall"] = rows["baseline_pts"] - mu        # B. points below his usual
    rows["typical_miss"] = ens.typical_miss(rows, mu)
    for level in [0.1, 0.25, 0.5, 0.75, 0.9]:
        rows[f"pts_p{int(level * 100)}"] = player_models.grid_quantile(grid, level)
    rows["prob_under_usual"] = player_models.grid_lookup(grid, rows["baseline_pts"].to_numpy())   # C.
    rows["under_80_line"] = player_models.under_threshold_line(rows["baseline_pts"].to_numpy())
    und = player_models.UnderEnsemble.load(MODEL_DIR)
    parts = und.parts(rows, player_models.grid_lookup(grid, rows["under_80_line"].to_numpy()))
    rows["under_prob"] = und.combine(parts)
    rows.loc[rows["baseline_pts"] < features.UNDER_MIN_BASELINE, "under_prob"] = np.nan
    rows["risk"] = np.select([rows["under_prob"] >= RISK_HIGH, rows["under_prob"] >= RISK_ELEVATED],
                             ["High", "Elevated"], "Normal")
    rows.loc[rows["under_prob"].isna(), "risk"] = "Not judged"
    rows["model_reasons"] = model_reasons(und.xgb, X)

    team_side = teams_out[["game_id", "team_id", "opp_def_rank", "scenario", "win_prob", "pred_pts"]].rename(
        columns={"opp_def_rank": "g_opp_def_rank", "scenario": "g_scenario", "win_prob": "g_win_prob",
                 "pred_pts": "g_pred_pts"})
    game = rows[["game_id", "team_id"]].merge(team_side, on=["game_id", "team_id"], how="left")
    rows["opp_def_rank"] = game["g_opp_def_rank"].to_numpy()
    rows["scenario"] = game["g_scenario"].to_numpy()
    rows["team_win_prob"] = game["g_win_prob"].to_numpy()
    rows["team_pred_pts"] = game["g_pred_pts"].to_numpy()
    rows["tags"] = [" · ".join(reason_tags(r, d)) for r, d in zip(rows.itertuples(), rows["opp_def_rank"])]

    missed = rows["p_team_games_missed"].fillna(0)
    rows["status"] = np.select(
        [rows["player_id"].isin(marked_out), missed >= features.OUT_AFTER_MISSED, missed >= 1],
        ["Out (marked)", "Likely out (missed " + missed.astype(int).astype(str) + " in a row)", "Missed last game"],
        "Available")
    rows["likely_out"] = rows["player_id"].isin(marked_out) | (missed >= features.OUT_AFTER_MISSED)
    rows["pts_vs_usual"] = rows["pred_pts"] - rows["baseline_pts"]
    # The day's ranking: available players he could be bet on, most likely to under-perform first.
    rankable = ~rows["likely_out"] & rows["under_prob"].notna()
    rows["under_rank"] = (rows["under_prob"].where(rankable).groupby(rows["game_date"])
                          .rank(ascending=False, method="first"))

    keep = (["game_id", "game_date", "player_id", "player", "position", "pos_group", "team_id", "team",
             "opp_team_id", "opp", "is_home", "status", "likely_out", "risk", "under_rank", "under_prob",
             "prob_under_usual", "under_80_line", "baseline_pts", "pred_pts", "exp_shortfall", "pts_vs_usual",
             "typical_miss", "pts_p10", "pts_p25", "pts_p50", "pts_p75", "pts_p90", "scenario",
             "team_win_prob", "team_pred_pts", "opp_def_rank", "tags", "model_reasons"]
            + [f"pts_{n}" for n in player_models.BASE_MODELS]
            + [f"pred_{t}" for t in features.PLAYER_TARGETS if t != "pts"]
            + ["p_l3_pts", "p_l5_pts", "p_l10_pts", "p_szn_pts", "p_ewm_pts", "p_l5_minutes", "p_szn_minutes",
               "p_l5_fga", "p_szn_fga", "p_l5_ts_pct", "p_szn_ts_pct", "p_l5_usg_pct", "p_szn_usg_pct",
               "p_l10_std_pts", "p_games_this_season", "p_team_games_missed", "p_h2h_games", "p_h2h_pts",
               "p_h2h_resid", "o_pos_l10_ratio", "o_supp_l10_ratio", "t_out_n", "t_out_pts"])
    out = rows[keep]
    grid_df = pd.DataFrame(grid, columns=[f"g{i}" for i in range(grid.shape[1])])
    grid_df.insert(0, "player_id", rows["player_id"].to_numpy())
    grid_df.insert(0, "game_id", rows["game_id"].to_numpy())
    feats = rows[["game_id", "player_id", "opp_team_id", "team_id", "game_date"] + list(SQL_FEATURES.values())]
    return out.sort_values(["game_date", "under_prob"], ascending=[True, False]), grid_df, feats


def save_to_sql(teams_out: pd.DataFrame, players_out: pd.DataFrame, feats: pd.DataFrame) -> None:
    """Write the predictions and the features behind them to the pred schema."""
    data.ensure_schema()
    now = datetime.now().replace(microsecond=0)
    # These games are being predicted again: replace their rows rather than adding to them.
    for table in ["team_prediction", "player_prediction", "player_game_features"]:
        data.delete_games(table, sorted(set(teams_out["game_id"])))
    metrics = OUTPUT_DIR / "metrics.json"
    trained = json.loads(metrics.read_text()).get("trained_at") if metrics.exists() else None

    t = teams_out.rename(columns={"opp_team_id": "opponent_team_id", "pred_pace": "pred_pace"})
    t = t[["game_id", "team_id", "opponent_team_id", "game_date", "is_home", "win_prob", "pred_pts", "pred_margin",
           "pred_pace"]].assign(predicted_at=now)
    t["game_date"] = pd.to_datetime(t["game_date"]).dt.date
    data.upsert(t, "team_prediction", ["game_id", "team_id"])

    p = players_out.rename(columns={"opp_team_id": "opponent_team_id", "pred_pts": "exp_pts",
                                    "under_prob": "prob_under_80", "tags": "warning_signs"})
    p = p[["game_id", "player_id", "opponent_team_id", "team_id", "game_date", "status", "likely_out",
           "baseline_pts", "exp_pts", "exp_shortfall", "typical_miss", "pts_p10", "pts_p25", "pts_p50", "pts_p75",
           "pts_p90", "prob_under_usual", "prob_under_80", "under_80_line", "risk", "under_rank", "pred_minutes",
           "pred_fga", "pred_reb", "pred_ast", "warning_signs", "model_reasons"]].copy()
    p["game_date"] = pd.to_datetime(p["game_date"]).dt.date
    p["predicted_at"], p["model_trained_at"] = now, pd.to_datetime(trained) if trained else None
    p["warning_signs"] = p["warning_signs"].str.slice(0, 500)
    p["model_reasons"] = p["model_reasons"].str.slice(0, 500)
    data.upsert(p, "player_prediction", ["game_id", "player_id", "opponent_team_id"])

    f = feats.rename(columns={v: k for k, v in SQL_FEATURES.items()}).rename(columns={"opp_team_id": "opponent_team_id"})
    f["game_date"] = pd.to_datetime(f["game_date"]).dt.date
    data.upsert(f, "player_game_features", ["game_id", "player_id", "opponent_team_id"])

    if MY_LINES.exists():
        lines = pd.read_csv(MY_LINES, dtype={"game_id": str})
        if not lines.empty:
            lines["game_id"] = lines["game_id"].str.zfill(10)
            lines["game_date"] = pd.to_datetime(lines["game_date"]).dt.date
            lines["entered_at"] = pd.to_datetime(lines["entered_at"])
            lines = lines.drop_duplicates(["game_id", "player_id", "line"], keep="last")
            data.upsert(lines[["game_id", "player_id", "line", "game_date", "under_odds", "prob_under", "entered_at"]],
                        "bet_line", ["game_id", "player_id", "line"])
    logger.info(f"saved to SQL: {len(t)} team rows, {len(p)} player rows, {len(f)} feature rows")


def run(start: str | None = None, days: int = 3) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    cols = json.loads((MODEL_DIR / "features.json").read_text())
    first = date.fromisoformat(start) if start else us_today()
    games = upcoming_games(first, days)
    logger.info(f"{len(games)} upcoming games from {first}")
    if games.empty:
        logger.warning("no upcoming games found; nothing to predict")
        return

    tg = data.team_games()
    team, _ = features.build_team_features(tg, games)
    table = league_table(tg)
    teams_out = predict_teams(team, cols["team"], games, table)

    marked = manual_out()
    pg = data.player_games()
    players, _ = features.build_player_features(pg, team, data.active_players(), marked)
    players_out, grid, feats = predict_players(players, cols["player"], teams_out, marked)

    # Recent games for every team and player shown, so the app needs no database.
    ids = set(players_out["player_id"])
    recent = pg[pg["player_id"].isin(ids)].sort_values("game_date").groupby("player_id").tail(10)
    team_ids = set(teams_out["team_id"])
    team_recent = tg[tg["team_id"].isin(team_ids)].sort_values("game_date").groupby("team_id").tail(10)
    season_logs = pg[pg["season"] == tg["season"].max()].sort_values(["player_id", "game_date"])

    season_logs.to_parquet(OUTPUT_DIR / "season_logs.parquet", index=False)
    teams_out.to_parquet(OUTPUT_DIR / "team_predictions.parquet", index=False)
    players_out.to_parquet(OUTPUT_DIR / "player_predictions.parquet", index=False)
    grid.to_parquet(OUTPUT_DIR / "player_grid.parquet", index=False)
    recent.to_parquet(OUTPUT_DIR / "player_recent.parquet", index=False)
    team_recent.to_parquet(OUTPUT_DIR / "team_recent.parquet", index=False)
    table.to_parquet(OUTPUT_DIR / "league_table.parquet", index=False)

    try:
        save_to_sql(teams_out, players_out, feats)
        data.prediction_results().to_parquet(OUTPUT_DIR / "track_record.parquet", index=False)
        data.bet_results().to_parquet(OUTPUT_DIR / "bet_results.parquet", index=False)
    except Exception as e:   # the app still works from the files above
        logger.error(f"could not save predictions to SQL: {e}")

    (OUTPUT_DIR / "prediction_info.json").write_text(json.dumps({
        "predicted_at": datetime.now().isoformat(timespec="seconds"),
        "first_date": str(games["game_date"].min().date()), "last_date": str(games["game_date"].max().date()),
        "games": int(len(games)), "players": int(len(players_out)), "data_to": str(tg["game_date"].max().date()),
        "marked_out": sorted(marked),
    }, indent=1))
    logger.info(f"wrote predictions: {len(teams_out) // 2} games, {len(players_out)} players")
