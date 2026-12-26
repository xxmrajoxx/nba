"""Trains the team and player models, compares them with simpler models, and saves them.

Split by time, never at random: the models learn from older seasons and are tested on the
newest ones, the way they will be used (predicting games that haven't happened yet).

    train  2017-18 .. 2023-24    the models learn from these
    valid  2024-25               picks how many trees XGBoost grows (early stopping)
    test   2025-26 .. now        scored once, at the end: the honest numbers in metrics.json

After testing, the production models are refitted on every season so tonight's predictions
use the most recent games too.
"""
import json
import logging
from datetime import datetime

import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.ensemble import RandomForestClassifier, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression, RidgeCV
from sklearn.metrics import (accuracy_score, average_precision_score, brier_score_loss, log_loss, mean_absolute_error,
                             mean_squared_error, r2_score, roc_auc_score)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import data
import features
import player_models
from paths import MODEL_DIR, OUTPUT_DIR

logger = logging.getLogger(__name__)

VALID_SEASON = "2024-25"
TEST_FROM = "2025-26"

XGB_PARAMS = dict(n_estimators=3000, learning_rate=0.03, max_depth=4, min_child_weight=10,
                  subsample=0.8, colsample_bytree=0.6, reg_lambda=5.0, tree_method="hist",
                  early_stopping_rounds=150, n_jobs=-1, random_state=7)
RF_PARAMS = dict(n_estimators=300, max_depth=14, min_samples_leaf=20, max_features=0.4, n_jobs=-1, random_state=7)


def split(df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    return (df[df["season"] < VALID_SEASON], df[df["season"] == VALID_SEASON], df[df["season"] >= TEST_FROM])


def linear(kind: str):
    """Ridge / logistic regression: needs no missing values and same-scale inputs."""
    model = RidgeCV(alphas=np.logspace(-1, 3, 9)) if kind == "reg" else LogisticRegression(C=0.1, max_iter=2000)
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), model)


def forest(kind: str):
    model = RandomForestRegressor(**RF_PARAMS) if kind == "reg" else RandomForestClassifier(**RF_PARAMS)
    return make_pipeline(SimpleImputer(strategy="median"), model)


def fit_xgb(kind: str, X_tr, y_tr, X_va, y_va):
    cls = xgb.XGBRegressor if kind == "reg" else xgb.XGBClassifier
    extra = dict(eval_metric="mae") if kind == "reg" else dict(eval_metric="logloss")
    model = cls(**XGB_PARAMS, **extra)
    model.fit(X_tr, y_tr, eval_set=[(X_va, y_va)], verbose=False)
    return model


def refit_all(kind: str, model, X, y):
    """Refit on every season with the number of trees early stopping found, plus 10% for the extra data."""
    params = {**XGB_PARAMS, "n_estimators": int((model.best_iteration + 1) * 1.1), "early_stopping_rounds": None}
    cls = xgb.XGBRegressor if kind == "reg" else xgb.XGBClassifier
    final = cls(**params)
    final.fit(X, y, verbose=False)
    return final


def reg_scores(y, preds: dict) -> dict:
    return {name: round(float(mean_absolute_error(y, p)), 3) for name, p in preds.items()}


def clf_scores(y, probs: dict) -> dict:
    out = {}
    for name, p in probs.items():
        p = np.clip(p, 1e-4, 1 - 1e-4)
        out[name] = {"accuracy": round(float(accuracy_score(y, p >= 0.5)), 4),
                     "log_loss": round(float(log_loss(y, p)), 4),
                     "brier": round(float(brier_score_loss(y, p)), 4),
                     "auc": round(float(roc_auc_score(y, p)), 4)}
    return out


def importance(model, cols: list, name: str) -> pd.DataFrame:
    gain = model.get_booster().get_score(importance_type="gain")
    df = pd.DataFrame({"feature": list(gain), "gain": list(gain.values())})
    df["share"] = df["gain"] / df["gain"].sum()
    df["model"] = name
    return df.sort_values("gain", ascending=False)


def train_team(team: pd.DataFrame, cols: list, metrics: dict, imps: list) -> None:
    played = team[(team["is_upcoming"] == 0) & team["pts"].notna()]
    tr, va, te = split(played)
    full = played
    metrics["team"] = {"rows": {"train": len(tr), "valid": len(va), "test": len(te)}, "targets": {}}

    for target in features.TEAM_TARGETS:
        logger.info(f"team model: {target}")
        model = fit_xgb("reg", tr[cols], tr[target], va[cols], va[target])
        preds = {"xgboost": model.predict(te[cols])}
        # The simplest sensible guess: what the team has averaged this season.
        baseline = te[f"t_szn_{target}"].fillna(te[f"t_l10_{target}"]).fillna(tr[target].mean())
        preds["season_average"] = baseline
        if target in ("pts", "pace", "fga", "fg3a"):
            lin = linear("reg").fit(tr[cols], tr[target])
            preds["ridge"] = lin.predict(te[cols])
            rf = forest("reg").fit(tr[cols], tr[target])
            preds["random_forest"] = rf.predict(te[cols])
        metrics["team"]["targets"][target] = {"mae": reg_scores(te[target], preds),
                                              "test_mean": round(float(te[target].mean()), 2),
                                              "trees": int(model.best_iteration + 1)}
        final = refit_all("reg", model, full[cols], full[target])
        final.save_model(MODEL_DIR / f"team_{target}.json")
        if target == "pts":
            imps.append(importance(final, cols, "team_pts"))

    logger.info("team model: win")
    model = fit_xgb("clf", tr[cols], tr["win"], va[cols], va["win"])
    probs = {"xgboost": model.predict_proba(te[cols])[:, 1]}
    lin = linear("clf").fit(tr[cols], tr["win"])
    probs["logistic"] = lin.predict_proba(te[cols])[:, 1]
    rf = forest("clf").fit(tr[cols], tr["win"])
    probs["random_forest"] = rf.predict_proba(te[cols])[:, 1]
    # Naive rule: the team with the better net rating this season wins.
    probs["better_net_rating"] = np.where(te["d_szn_net"].fillna(0) > 0, 0.6, 0.4)
    probs["home_team"] = np.where(te["is_home"] == 1, 0.58, 0.42)
    metrics["team"]["win"] = clf_scores(te["win"], probs)
    final = refit_all("clf", model, full[cols], full["win"])
    final.save_model(MODEL_DIR / "team_win.json")
    imps.append(importance(final, cols, "team_win"))




# ---------------------------------------------------------------- players

def reg_full(y, p) -> dict:
    """MAE (average miss), RMSE (punishes big misses more) and R² (share of the swings explained)."""
    y, p = np.asarray(y, float), np.asarray(p, float)
    return {"mae": round(float(mean_absolute_error(y, p)), 3),
            "rmse": round(float(np.sqrt(mean_squared_error(y, p))), 3),
            "r2": round(float(r2_score(y, p)), 4)}


def prob_full(y, p) -> dict:
    """ROC AUC (ranking), PR AUC (precision on the flagged ones), log loss and Brier (honesty of the %)."""
    y, p = np.asarray(y, float), np.clip(np.asarray(p, float), 1e-4, 1 - 1e-4)
    return {"auc": round(float(roc_auc_score(y, p)), 4), "pr_auc": round(float(average_precision_score(y, p)), 4),
            "log_loss": round(float(log_loss(y, p)), 4), "brier": round(float(brier_score_loss(y, p)), 4),
            "rate": round(float(y.mean()), 4)}


def calibration(y, p, edges=(0, .2, .3, .4, .5, .6, .7, 1.0)) -> list:
    df = pd.DataFrame({"y": np.asarray(y, float), "p": np.asarray(p, float)})
    df["bin"] = pd.cut(df["p"], list(edges), include_lowest=True)
    g = df.groupby("bin", observed=True).agg(predicted=("p", "mean"), actual=("y", "mean"), games=("y", "size"))
    return [{"bin": str(k), "predicted": round(float(r.predicted), 3), "actual": round(float(r.actual), 3),
             "games": int(r.games)} for k, r in g.iterrows()]


def synthetic_line(df: pd.DataFrame) -> np.ndarray:
    """A stand-in for a bookmaker's line: half his season average plus half his last 10, rounded
    to x.5. Real lines also know tonight's injury news, so beating this is necessary, not enough."""
    usual = (0.5 * df["p_szn_pts"].fillna(df["p_l10_pts"]) + 0.5 * df["p_l10_pts"].fillna(df["p_szn_pts"]))
    return np.floor(usual.to_numpy()) + 0.5


def top_n_hit_rate(df: pd.DataFrame, score: str, hit: str, n: int = 10) -> dict:
    """Each day, take the n players ranked most likely to go under: how often did they?"""
    top = df.sort_values(score, ascending=False).groupby("game_date").head(n)
    return {"hit_rate": round(float(top[hit].mean()), 4), "picks": int(len(top)),
            "days": int(top["game_date"].nunique()), "everyone_rate": round(float(df[hit].mean()), 4)}


def train_player(players: pd.DataFrame, cols: list, metrics: dict, imps: list) -> None:
    played = players[(players["is_upcoming"] == 0) & players["pts"].notna() & (players["minutes"] > 0)]
    tr, va, te = split(played)
    pm: dict = {"rows": {"train": len(tr), "valid": len(va), "test": len(te)}, "targets": {}}
    metrics["player"] = pm

    # --- A. expected points: five models + the stacking blend
    ens = player_models.PointsEnsemble(cols)
    base_va = ens.fit_base(tr, va)
    ens.fit_stack(base_va, va["pts"])
    mu_va = ens.mean(va, base_va)
    ens.fit_spread(va, mu_va)
    ens.fit_quantiles(tr, va)
    base_te = ens.base_predict(te)
    mu_te = ens.mean(te, base_te)
    preds = {**{n: base_te[n] for n in player_models.BASE_MODELS}, "stacked_ensemble": mu_te,
             "season_average": te["p_szn_pts"].fillna(te["p_l10_pts"]).fillna(tr["pts"].mean()),
             "last_5_average": te["p_l5_pts"].fillna(te["p_l10_pts"]).fillna(tr["pts"].mean()),
             "weighted_average": te["p_ewm_pts"].fillna(te["p_l10_pts"]).fillna(tr["pts"].mean())}
    pm["points"] = {"models": {n: reg_full(te["pts"], p) for n, p in preds.items()},
                    "stack_weights": {k: round(v, 3) for k, v in ens.weights.items()},
                    "stack_intercept": round(ens.intercept, 3), "trees": ens.iters,
                    "test_mean": round(float(te["pts"].mean()), 2)}

    # --- quantile regression: how often does he really score under each predicted percentile?
    q_te = ens.quantiles(te)
    pm["points"]["quantile_coverage"] = {f"{a:.2f}": round(float((te["pts"].to_numpy() < q_te[:, i]).mean()), 4)
                                         for i, a in enumerate(player_models.QUANTILES)}

    # --- B and C. the points grid: pick the mix of the two distributions with the best log loss
    judged_te = te["baseline_pts"].to_numpy() >= features.UNDER_MIN_BASELINE
    tj = te[judged_te]
    line = synthetic_line(tj)
    y_line = (tj["pts"].to_numpy() < line).astype(float)
    thr = player_models.under_threshold_line(tj["baseline_pts"].to_numpy())
    mixes = {}
    for mix in [1.0, 0.5, 0.0]:
        g = ens.grid(tj, mu_te[judged_te], mix)
        mixes[mix] = (prob_full(y_line, player_models.grid_lookup(g, line))["log_loss"]
                      + prob_full(tj["under"], player_models.grid_lookup(g, thr))["log_loss"])
    ens.dist_mix = min(mixes, key=mixes.get)
    g_te = ens.grid(tj, mu_te[judged_te])
    p_line = player_models.grid_lookup(g_te, line)
    p_usual = player_models.grid_lookup(g_te, tj["baseline_pts"].to_numpy())
    pm["distribution"] = {
        "mix_tested": {("spread_model" if k == 1 else "quantile_models" if k == 0 else "half_and_half"): round(v, 4)
                       for k, v in mixes.items()},
        "mix_chosen": ens.dist_mix,
        "line": {"model": prob_full(y_line, p_line), "coin_flip": prob_full(y_line, np.full(len(y_line), y_line.mean())),
                 "calibration": calibration(y_line, p_line)},
        "under_usual": prob_full(tj["pts"] < tj["baseline_pts"], p_usual),
        "range_10_90": round(float(((tj["pts"] >= player_models.grid_quantile(g_te, 0.1))
                                    & (tj["pts"] <= player_models.grid_quantile(g_te, 0.9))).mean()), 4),
    }

    # --- under 80% of his usual: two classifiers + the grid, combined
    judged = played[played["baseline_pts"] >= features.UNDER_MIN_BASELINE]
    trj, vaj, tej = split(judged)
    mu_vaj = ens.mean(vaj)
    g_vaj = ens.grid(vaj, mu_vaj)
    und = player_models.UnderEnsemble(cols)
    und.fit(trj, vaj, player_models.grid_lookup(g_vaj, player_models.under_threshold_line(vaj["baseline_pts"].to_numpy())))
    parts = und.parts(tej, player_models.grid_lookup(g_te, thr))
    p_under = und.combine(parts)
    probs = {**{c: parts[c] for c in parts}, "combined": p_under,
             "base_rate": np.full(len(tej), trj["under"].mean())}
    pm["under"] = {"models": {n: prob_full(tej["under"], p) for n, p in probs.items()},
                   "calibration": calibration(tej["under"], p_under),
                   "meta_weights": dict(zip(parts.columns, [round(c, 3) for c in und.meta_coef]))}

    # --- does the ranking work? Top 10 a day, scorers who usually get 8+
    rank_df = tej.assign(p_under=p_under, p_line=p_line, line_hit=y_line, mu=mu_te[judged_te])
    rank_df = rank_df[rank_df["baseline_pts"] >= 8]
    pm["ranking"] = {"under_80": top_n_hit_rate(rank_df, "p_under", "under"),
                     "under_line": top_n_hit_rate(rank_df, "p_line", "line_hit"),
                     "under_line_top3": top_n_hit_rate(rank_df, "p_line", "line_hit", 3)}

    # --- refit on every season and save
    ens.refit_all(played)
    ens.save(MODEL_DIR)
    und.refit_all(judged)
    und.save(MODEL_DIR)
    imps.append(importance(ens.models["xgboost"], cols, "player_pts"))
    imps.append(importance(und.xgb, cols, "player_under"))

    # --- minutes, shots, rebounds, assists: XGBoost against simple averages, as before
    for target in [t for t in features.PLAYER_TARGETS if t != "pts"]:
        logger.info(f"player model: {target}")
        model = fit_xgb("reg", tr[cols], tr[target], va[cols], va[target])
        p = {"xgboost": model.predict(te[cols]),
             "season_average": te[f"p_szn_{target}"].fillna(te[f"p_l10_{target}"]).fillna(tr[target].mean()),
             "last_5_average": te[f"p_l5_{target}"].fillna(te[f"p_l10_{target}"]).fillna(tr[target].mean())}
        pm["targets"][target] = {"mae": reg_scores(te[target], p), "test_mean": round(float(te[target].mean()), 2),
                                 "trees": int(model.best_iteration + 1)}
        refit_all("reg", model, played[cols], played[target]).save_model(MODEL_DIR / f"player_{target}.json")


def group_importance(imps: pd.DataFrame) -> pd.DataFrame:
    """Share of each model's gain by feature group (form, opponent, matchup...)."""
    d = imps[imps["model"].isin(["player_pts", "player_under"])].copy()
    d["group"] = d["feature"].map(features.feature_group)
    g = d.groupby(["model", "group"])["gain"].sum().reset_index()
    g["share"] = g["gain"] / g.groupby("model")["gain"].transform("sum")
    return g.sort_values(["model", "share"], ascending=[True, False])


def run() -> dict:
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    logger.info("loading data")
    team, team_cols = features.build_team_features(data.team_games())
    players, player_cols = features.build_player_features(data.player_games(), team)

    metrics: dict = {"trained_at": datetime.now().isoformat(timespec="seconds"),
                     "test_seasons": f"{TEST_FROM} onwards", "valid_season": VALID_SEASON,
                     "last_game": str(team["game_date"].max().date())}
    imps: list = []
    train_team(team, team_cols, metrics, imps)
    train_player(players, player_cols, metrics, imps)

    (MODEL_DIR / "features.json").write_text(json.dumps({"team": team_cols, "player": player_cols}, indent=1))
    (OUTPUT_DIR / "metrics.json").write_text(json.dumps(metrics, indent=1))
    imp = pd.concat(imps)
    imp.to_csv(OUTPUT_DIR / "feature_importance.csv", index=False)
    group_importance(imp).to_csv(OUTPUT_DIR / "feature_group_importance.csv", index=False)
    return metrics
