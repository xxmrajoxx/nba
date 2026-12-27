"""Predicts the games that haven't started, saves them to SQL (frozen at tip-off) and refreshes the
files the app reads, including every past prediction next to its result."""
import json
import logging
import re
import unicodedata

import joblib
import numpy as np
import pandas as pd

import db
import features
import load
import models
from paths import MODEL_DIR, OUTPUT_DIR
from train import BIG_GAP, SMALL_GAP, T, M, apply_blends

logger = logging.getLogger(__name__)

# Chance of playing for each injury-report status.
P_PLAY = {"out": 0.0, "suspension": 0.0, "injured reserve": 0.0, "doubtful": 0.15, "questionable": 0.5, "day-to-day": 0.5, "probable": 0.9}


def name_key(s: str) -> str:
    """'Luka Dončić' and 'Luka Doncic Jr.' -> 'lukadoncic'."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z]", "", re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", s))


def injury_status(game_ids: list) -> pd.DataFrame:
    """The latest injury report as each player's chance of playing, for each game."""
    inj = db.read_sql("SELECT * FROM tot.injury WHERE snapshot_at = (SELECT MAX(snapshot_at) FROM tot.injury)")
    pl = db.read_sql("""SELECT player_id, player, team_id FROM (SELECT player_id, player, team_id,
                        ROW_NUMBER() OVER (PARTITION BY player_id ORDER BY game_date DESC) AS n FROM tot.player_game) AS x WHERE n = 1""")
    pl["key"], inj["key"] = pl["player"].map(name_key), inj["player"].map(name_key)
    # Same name on two players: the one whose last game was for this team wins.
    m = inj.merge(pl[["key", "player_id", "team_id"]], on="key", suffixes=("", "_last"))
    m = m.assign(same=m["team_id"] == m["team_id_last"]).sort_values("same").drop_duplicates(["team_id", "key"], keep="last")
    m["p_play"] = m["status"].str.lower().map(P_PLAY).fillna(0.5)
    return m[["player_id", "p_play", "status", "detail"]].merge(pd.DataFrame({"game_id": game_ids}), how="cross")


def breakdown(b: dict, g: pd.DataFrame, reg_total: pd.Series) -> pd.DataFrame:
    """How the predicted total is built up, in points: league average, then what each group of features
    adds or takes off. The groups come from the tree models; the last step is where the blend differs."""
    c = b["total"].contributions(g)
    by = c.T.groupby(c.columns.map(features.group_of)).sum().T
    out = pd.DataFrame({"league average": g["lg_reg"], "team ratings & pace": g["exp_total"] - g["lg_reg"]}, index=g.index).join(
        by.rename(columns={"ratings": "ratings (fine-tuning)", "league": "league trend"}))
    out["other models"] = reg_total - out.sum(axis=1)
    return out


def out_list(c: pd.DataFrame, game_id: str, team_id: int) -> str:
    x = c[(c["game_id"] == game_id) & (c["team_id"] == team_id) & (c["avail"] < 1)].sort_values("v_min", ascending=False)
    label = lambda p: "" if p == 0 else f", {p:.0%} to play"  # noqa: E731
    return "; ".join(f"{r.player} ({r.v_pts * r.v_min / 36:.0f} pts{label(r.avail)})" for r in x.itertuples())[:600]


def run(days: int = 2, refresh: bool = True) -> None:
    OUTPUT_DIR.mkdir(exist_ok=True)
    db.ensure_schema()
    today = load.us_today()
    if refresh:
        load.run()
        load.load_upcoming(today, today + pd.Timedelta(days=days - 1))
        load.load_injuries()

    sched = features.read_schedule()
    played = set(db.read_sql("SELECT DISTINCT game_id FROM dbo.team_game_log WHERE season = :s", {"s": sched["season"].max()})["game_id"])
    late = sched[(sched["season"] == sched["season"].max()) & (sched["game_date"] < today) & ~sched["game_id"].isin(played)]
    if len(late):
        logger.warning(f"{len(late)} finished games aren't in the database yet (first: {late['game_date'].min().date()}). "
                       "Run the daily pipeline first, or their results are missing from the averages.")
    now_et = pd.Timestamp.now("America/New_York").tz_localize(None)
    window = sched[sched["game_date"].between(today, today + pd.Timedelta(days=days - 1)) & ~sched["game_id"].isin(played)]
    open_games = window[window["tip"] > now_et]
    if open_games.empty:
        logger.info("no upcoming games in the window")
    else:
        predict_games(window, set(open_games["game_id"]))
    export()


def predict_games(window: pd.DataFrame, open_ids: set) -> None:
    b = joblib.load(MODEL_DIR / "bundle.joblib")
    status = injury_status(list(window["game_id"]))
    g, cand = features.build(window, status)
    up = g[g["is_upcoming"] == 1].reset_index(drop=True)
    up = up[up["game_id"].isin(open_ids)].reset_index(drop=True)
    p = pd.concat([up, b["total"].predict(up).add_prefix("t_"), b["margin"].predict(up).add_prefix("m_")], axis=1)
    r = apply_blends(p, b["blends"])
    spread = b["blends"]["spread"]
    pmf = spread.pmf(r["pred_reg_total"], up["exp_margin_abs"])
    gap = r["pred_total"] - up["line"]
    # The honest chance: start from the bookmaker's line and move only as far as the model has earned.
    trusted_reg = r["pred_reg_total"] - (1 - b["trust"]) * gap.fillna(0)
    p_over, _ = models.over_under(spread.pmf(trusted_reg, up["exp_margin_abs"]), up["line"].fillna(0))
    ids = window.set_index("game_id")
    now = pd.Timestamp.now("UTC").tz_localize(None).floor("s")
    tip = ids["tip"].reindex(up["game_id"]).dt.tz_localize("America/New_York").dt.tz_convert("UTC").dt.tz_localize(None).to_numpy()
    out = pd.DataFrame({
        "game_id": up["game_id"], "season": up["season"], "game_date": up["game_date"].dt.date, "tip_utc": tip,
        "predicted_at": now, "trained_at": pd.Timestamp(b["trained_at"]),
        "home_team_id": up["h_team_id"].astype(int), "away_team_id": up["a_team_id"].astype(int),
        "pred_total": r["pred_total"], "pred_reg_total": r["pred_reg_total"],
        "pred_home": (r["pred_total"] + r["pred_margin"]) / 2, "pred_away": (r["pred_total"] - r["pred_margin"]) / 2,
        "low10": r["low10"], "high90": r["high90"], "p_overtime": r["p_overtime"],
        "home_win_prob": r["home_win_prob"], **{c: up[c] for c in ["line", "line_open", "over_odds", "under_odds", "spread", "home_ml", "away_ml", "mkt_home_win"]},
        "gap": gap, "p_over": np.where(up["line"].notna(), p_over, np.nan),
        "pick": np.where(up["line"].isna(), None, np.where(gap > 0, "Over", "Under")),
        "tier": np.where(up["line"].isna(), None, np.select([gap.abs() >= BIG_GAP, gap.abs() >= SMALL_GAP], ["Big gap", "Small gap"], "Pass")),
        "home_out": [out_list(cand, x, t) for x, t in zip(up["game_id"], up["h_team_id"])],
        "away_out": [out_list(cand, x, t) for x, t in zip(up["game_id"], up["a_team_id"])]})
    clean = out.astype(object).where(out.notna(), None)
    # Only before tip-off: a prediction can never be changed once the game has started.
    db.upsert(clean, "prediction", ["game_id"], "AND s.predicted_at < t.tip_utc")
    db.upsert(clean[["game_id", "predicted_at", "pred_total", "line", "home_win_prob", "pick", "tier"]], "prediction_log", ["game_id", "predicted_at"])
    logger.info(f"saved {len(out)} predictions")

    # --- files for the app
    extra = up[["game_id", "tip", "h_team", "a_team", "h_coach", "a_coach", "exp_pace", "lg_reg", "refs", "tip_local", "weekend"]]
    show = ["adj_off", "adj_def", "adj_pace", "streak", "l5_tot", "szn_tot", "ew_tot", "ew_reg", "ew_al_reg", "hot_off", "hot_def", "hot_3p", "rest", "b2b", "in4",
            "travel_km", "l10_over", "l10_win", "coach_pace", "coach_tot", "coach_games", "out_pts", "new_out_pts", "games", "szn_win"]
    side = up[[f"{s}_{c}" for s in "ha" for c in show]]
    pd.concat([out.drop(columns=["season"]), extra.drop(columns="game_id"), side, p[T + M],
               up[["exp_total", "exp_margin", "lg_off", "lg_pace"]]], axis=1).to_parquet(OUTPUT_DIR / "upcoming.parquet", index=False)
    br = breakdown(b, up, r["pred_reg_total"])
    br["overtime"] = r["pred_total"] - r["pred_reg_total"]
    br.insert(0, "game_id", up["game_id"])
    br.to_parquet(OUTPUT_DIR / "breakdown.parquet", index=False)
    pd.DataFrame(pmf, columns=[str(i) for i in models.POINTS]).assign(game_id=up["game_id"]).to_parquet(OUTPUT_DIR / "grid.parquet", index=False)
    cand[cand["game_id"].isin(open_ids)].merge(status[["player_id", "game_id", "status", "detail"]], on=["player_id", "game_id"], how="left").to_parquet(
        OUTPUT_DIR / "players.parquet", index=False)
    team_table(g)


def team_table(g: pd.DataFrame) -> None:
    """Every team right now: ratings, pace, form."""
    rt = features.adjusted_ratings(features.read_games())
    now = rt[rt["game_date"].isna()].drop(columns="game_date")
    raw = features.read_games()
    s = raw[raw["season"] == raw["season"].max()].sort_values("game_date")
    opp = s[["game_id", "team", "reg", "final"]].rename(columns={"team": "opp", "reg": "opp_reg", "final": "opp_final"})
    s = s.merge(opp, on=["game_id", "opp"])
    s["tot"], s["w"] = s["reg"] + s["opp_reg"], (s["final"] > s["opp_final"]).astype(int)
    s = s.merge(g[["game_id", "line"]], on="game_id", how="left")
    s["over"] = np.where(s["line"].isna() | (s["final"] + s["opp_final"] == s["line"]), np.nan, (s["final"] + s["opp_final"] > s["line"]).astype(float))
    t = s.groupby("team").agg(played=("w", "size"), wins=("w", "sum"), pts=("reg", "mean"), allowed=("opp_reg", "mean"), total=("tot", "mean"),
                              overs=("over", "mean")).reset_index()
    t["total_l5"] = t["team"].map(s.groupby("team")["tot"].apply(lambda x: x.tail(5).mean()))
    t["pts_l5"] = t["team"].map(s.groupby("team")["reg"].apply(lambda x: x.tail(5).mean()))
    t["streak"] = t["team"].map(s.groupby("team")["w"].apply(lambda x: int(features._streak(pd.concat([x, pd.Series([np.nan])])).iloc[-1])))
    t = t.merge(now[["team", "adj_off", "adj_def", "adj_pace"]], on="team")
    coach = pd.read_csv(features.COACHES_CSV, parse_dates=["start_date"]).sort_values("start_date").groupby("team")["coach"].last()
    t["coach"] = t["team"].map(coach)
    t.to_parquet(OUTPUT_DIR / "teams.parquet", index=False)


def export() -> None:
    """Every saved prediction with its result, for the app's track record."""
    r = db.read_sql("SELECT * FROM tot.v_result ORDER BY game_date, game_id")
    text = ["game_id", "season", "game_date", "home", "away", "predicted_at", "tip_utc", "pick", "tier", "result"]
    for c in r.columns.difference(text):      # a column with no results yet arrives as None, not as a missing number
        r[c] = pd.to_numeric(r[c])
    r.to_parquet(OUTPUT_DIR / "track_record.parquet", index=False)
    db.read_sql("SELECT * FROM tot.prediction_log ORDER BY predicted_at").to_parquet(OUTPUT_DIR / "prediction_log.parquet", index=False)
    done = r[r["result"].notna()]
    (OUTPUT_DIR / "info.json").write_text(json.dumps({
        "predicted_at": pd.Timestamp.now("UTC").tz_localize(None).isoformat(timespec="seconds"), "graded": len(done),
        "data_to": str(db.read_sql("SELECT MAX(game_date) AS d FROM dbo.team_game_log")["d"].iloc[0])[:10]}))
    logger.info(f"track record: {len(r)} predictions, {len(done)} graded")
