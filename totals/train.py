"""Tests the models on every season since 2019-20 the way they would really have been used, then trains
the final ones on everything.

The test ("walk-forward"): stand at the start of each half-season, train only on games before it, predict
the half-season, move on. Blend weights, the spread and the win chances also only use earlier predictions.

It is run twice:
    late news   knows who really played. Fair against the CLOSING line, which knows it too.
    day before  only knows who missed the previous game. Fair against the OPENING line. (With late news the
                model "beats" opening lines 60% of the time, but that is hindsight, not skill.)
"""
import json
import logging

import joblib
import numpy as np
import pandas as pd
from scipy.stats import poisson
from sklearn.linear_model import LogisticRegression

import features
import models
from paths import MODEL_DIR, OUTPUT_DIR

logger = logging.getLogger(__name__)

FIRST_TEST = "2019-20"
REPORT_FROM = "2020-21"      # the season before it is needed to learn the first blend weights
# ESPN BET's 2024-25 opening lines are unreliable (9% "moved" 8+ points), so no claim rests on them.
BAD_OPENERS = ["2024-25"]
BIG_GAP, SMALL_GAP = 3.0, 1.5
BREAK_EVEN = 0.524           # at the usual odds of 1.91
T = [f"t_{m}" for m in models.TOTAL_MEMBERS]
M = [f"m_{m}" for m in models.MARGIN_MEMBERS]


def usable(g: pd.DataFrame) -> pd.DataFrame:
    """Played games, minus the first month of 2017-18 (nothing to average yet)."""
    return g[(g["is_upcoming"] == 0) & g["reg_total"].notna() & g["exp_total"].notna()
             & ~((g["season"] == "2017-18") & (g["season_day"] < 30))].reset_index(drop=True)


def fit_blends(p: pd.DataFrame) -> dict:
    """Everything learned from out-of-sample predictions `p`: blend weights, spread, win chances."""
    out = {"w_total": models.stack_weights(p[T].sub(p["exp_total"], axis=0).to_numpy(), (p["reg_total"] - p["exp_total"]).to_numpy()),
           "w_margin": models.stack_weights(p[M].sub(p["exp_margin"], axis=0).to_numpy(), (p["final_margin"] - p["exp_margin"]).to_numpy())}
    out["spread"] = models.Spread().fit(p[T].to_numpy() @ out["w_total"], p)
    m = (p[M].to_numpy() @ out["w_margin"]).reshape(-1, 1)
    out["win"] = LogisticRegression(C=10).fit(m, p["h_win"].astype(int))
    return out


def apply_blends(p: pd.DataFrame, b: dict) -> pd.DataFrame:
    r = pd.DataFrame(index=p.index)
    r["pred_reg_total"] = p[T].to_numpy() @ b["w_total"]
    r["pred_margin"] = p[M].to_numpy() @ b["w_margin"]
    r["p_overtime"] = b["spread"].p_ot(p["exp_margin_abs"])
    r["pred_total"] = b["spread"].final_mean(r["pred_reg_total"], p["exp_margin_abs"])
    r["home_win_prob"] = b["win"].predict_proba(r[["pred_margin"]].to_numpy())[:, 1]
    pmf = b["spread"].pmf(r["pred_reg_total"], p["exp_margin_abs"])
    r["low10"], r["high90"] = models.quantile(pmf, 0.1), models.quantile(pmf, 0.9)
    return r


def walk_forward(g: pd.DataFrame, label: str) -> pd.DataFrame:
    g = g.assign(fold=g["season"] + np.where(g["season_day"] < 75, "a", "b"))
    parts = []
    for f in sorted(x for x in g["fold"].unique() if x >= FIRST_TEST):
        te = g[g["fold"] == f]
        tr = g[g["game_date"] < te["game_date"].min()]
        a = models.TotalEnsemble().fit(tr).predict(te).add_prefix("t_")
        b = models.MarginEnsemble().fit(tr).predict(te).add_prefix("m_")
        te = pd.concat([te, a, b], axis=1)
        if len(parts) >= 2:
            te = pd.concat([te, apply_blends(te, fit_blends(pd.concat(parts)))], axis=1)
        parts.append(te)
        logger.info(f"walk-forward ({label}): {f}, {len(te)} games")
    return pd.concat(parts, ignore_index=True)


# ------------------------------------------------------------------ scoring
def bets(x: pd.DataFrame, line: str) -> pd.DataFrame:
    """What betting the model's side of `line` in every game would have done (1 unit each)."""
    d = x[x[line].notna() & x["pred_total"].notna()]
    gap, diff = d["pred_total"] - d[line], d["final_total"] - d[line]
    odds = pd.Series(np.where(gap > 0, d["over_odds"], d["under_odds"]), d.index).fillna(1.909) if line == "line" else 1.909
    won = np.sign(gap) == np.sign(diff)
    out = pd.DataFrame({"season": d["season"], "gap": gap, "push": diff == 0, "won": won & (diff != 0)})
    out["profit"] = np.where(out["push"], 0, np.where(out["won"], odds - 1, -1))
    return out


def bet_summary(b: pd.DataFrame) -> dict:
    n = int((~b["push"]).sum())
    return {"bets": n, "hit": round(float(b.loc[~b["push"], "won"].mean()), 4) if n else None,
            "roi": round(float(b["profit"].mean()), 4) if n else None,
            "luck_range": round(float(1.96 * 0.5 / np.sqrt(n)), 4) if n else None}


def evaluate(late: pd.DataFrame, early: pd.DataFrame) -> dict:
    p = late[(late["season"] >= REPORT_FROM) & late["pred_total"].notna()]
    out = {"games": len(p)}
    reg = {m[2:]: p[m] for m in T} | {"blend": p["pred_reg_total"], "ratings_only": p["exp_total"], "league_average": p["lg_reg"]}
    out["members"] = {k: {"mae": round(float((p["reg_total"] - v).abs().mean()), 3),
                          "rmse": round(float(((p["reg_total"] - v) ** 2).mean() ** 0.5), 3)} for k, v in reg.items()}
    q = p[p["line"].notna()]
    ot = lambda f: round(float(f.abs().mean()), 3)  # noqa: E731
    out["vs_line"] = {"games": len(q), "model_mae": ot(q["final_total"] - q["pred_total"]), "line_mae": ot(q["final_total"] - q["line"])}
    out["by_season"] = [{"season": s, "games": len(x), "model_mae": ot(x["final_total"] - x["pred_total"]),
                         "line_mae": ot(x["final_total"] - x["line"]), **{f"close_{k}": v for k, v in bet_summary(bets(x, "line")).items()}}
                        for s, x in q.groupby("season")]
    # Is the spread honest? 80% of games should land inside the 10%-90% range. Poisson's range is too narrow.
    plo, phi = poisson.ppf(0.1, q["pred_total"]), poisson.ppf(0.9, q["pred_total"])
    y = q["final_total"]
    out["range_80"] = {"model": round(float(((y >= q["low10"]) & (y <= q["high90"])).mean()), 3),
                       "poisson": round(float(((y >= plo) & (y <= phi)).mean()), 3)}
    # Bets against closing lines (late news) and opening lines (day-before knowledge).
    e = early[(early["season"] >= REPORT_FROM) & early["pred_total"].notna() & ~early["season"].isin(BAD_OPENERS)]
    close, opened = bets(p, "line"), bets(e, "line_open")
    out["bets"] = [{"line": name, "min_gap": k, **bet_summary(b[b["gap"].abs() >= k])}
                   for name, b in [("closing", close), ("opening", opened)] for k in [0, 1, 2, 3, 4, 5, 6]]
    out["opening_by_season"] = [{"season": s, **bet_summary(x[x["gap"].abs() >= BIG_GAP])} for s, x in opened.groupby("season")]
    z = e[e["line_open"].notna() & e["line"].notna()]
    gap, move = z["pred_total"] - z["line_open"], z["line"] - z["line_open"]
    big = (gap.abs() >= BIG_GAP) & (move != 0)
    out["line_moves_to_model"] = round(float((np.sign(gap) == np.sign(move))[big].mean()), 3)
    # Winners
    w = p[p["mkt_home_win"].notna()]
    clip = lambda v: np.clip(v, 1e-4, 1 - 1e-4)  # noqa: E731
    ll = lambda v: round(float(-(w["h_win"] * np.log(clip(v)) + (1 - w["h_win"]) * np.log(1 - clip(v))).mean()), 4)  # noqa: E731
    out["winner"] = {"games": len(w), "home_team_won": round(float(w["h_win"].mean()), 4),
                     "model": {"accuracy": round(float(((w["home_win_prob"] > 0.5) == (w["h_win"] == 1)).mean()), 4), "log_loss": ll(w["home_win_prob"])},
                     "bookmaker": {"accuracy": round(float(((w["mkt_home_win"] > 0.5) == (w["h_win"] == 1)).mean()), 4), "log_loss": ll(w["mkt_home_win"])}}
    bins = pd.cut(w["home_win_prob"], np.arange(0, 1.01, 0.1))
    cal = w.groupby(bins, observed=True).agg(predicted=("home_win_prob", "mean"), actual=("h_win", "mean"), games=("h_win", "size"))
    out["winner_calibration"] = cal.round(4).reset_index(drop=True).to_dict("records")
    return out


def line_trust(late: pd.DataFrame) -> float:
    """How much of the gap between the model and a closing line turns out to be real (0 = none, 1 = all).
    Kept between 0 and 0.5. This is what turns a gap into an honest chance."""
    p = late[late["pred_total"].notna() & late["line"].notna()]
    d, y = p["pred_total"] - p["line"], p["final_total"] - p["line"]
    return float(np.clip((d * y).sum() / (d ** 2).sum(), 0, 0.5))


def importance(ens: models.TotalEnsemble, g: pd.DataFrame) -> pd.DataFrame:
    c = ens.contributions(g.tail(3000)).abs().mean().rename("points").rename_axis("feature").reset_index()
    c["group"] = c["feature"].map(features.group_of)
    return c.sort_values("points", ascending=False)


def run() -> None:
    MODEL_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)
    logger.info("building features")
    g = usable(features.build()[0])
    late = walk_forward(g, "late news")
    early = walk_forward(usable(features.build(late_news=False)[0]), "day before")
    metrics = evaluate(late, early)
    metrics |= {"trained_at": pd.Timestamp.now("UTC").tz_localize(None).isoformat(timespec="seconds"),
                "data_to": str(g["game_date"].max().date()), "train_games": len(g), "line_trust": round(line_trust(late), 3)}

    logger.info("training the final models on every game")
    total, margin = models.TotalEnsemble().fit(g), models.MarginEnsemble().fit(g)
    blends = fit_blends(late)
    metrics["weights"] = {m: round(float(w), 3) for m, w in zip(models.TOTAL_MEMBERS, blends["w_total"])}
    joblib.dump({"total": total, "margin": margin, "blends": blends, "trust": metrics["line_trust"],
                 "trained_at": metrics["trained_at"]}, MODEL_DIR / "bundle.joblib")
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=1))
    importance(total, g).to_csv(OUTPUT_DIR / "importance.csv", index=False)
    keep = ["game_id", "season", "game_date", "h_team", "a_team", "pred_total", "pred_margin", "home_win_prob", "low10", "high90", "line", "line_open",
            "over_odds", "under_odds", "spread", "mkt_home_win", "h_final", "a_final", "final_total", "reg_total", "ot_periods", "h_win"]
    b = late.loc[late["pred_total"].notna(), keep]
    b = b.merge(early[["game_id", "pred_total"]].rename(columns={"pred_total": "pred_total_early"}), on="game_id", how="left")
    b.to_parquet(OUTPUT_DIR / "backtest.parquet", index=False)
    logger.info(json.dumps({k: metrics[k] for k in ["members", "vs_line", "range_80", "bets", "winner", "weights", "line_trust"]}, indent=1))
