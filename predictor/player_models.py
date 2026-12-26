"""The player points ensemble: expected points, the spread around them, and the chance of
scoring under any line.

    1. Five base models predict points:      XGBoost, LightGBM, CatBoost, random forest, ElasticNet
    2. A stacking blend combines them:       non-negative weights learned on a season none of them saw
    3. A spread model says how far off       predicts the typical miss for this player tonight
       the blend usually is for this kind     (a streaky 3-point shooter swings more than a center)
       of player and game
    4. The distribution of past misses       turns "expected 16.5, typical miss 5" into the chance of
       (scaled by the spread)                 scoring under 14.5, 18.5, ... any line
    5. Quantile regression (LightGBM)        predicts the 10th..90th percentile directly; its
                                              distribution is averaged with step 4's

Everything ends up as a "points grid": for each player-game, P(scores under 0.5), P(under 1.5),
... P(under 70.5). Any line, the 80%-of-usual threshold, the range shown in the app, all come
from that one grid, so the numbers always agree with each other.

Under-performance ("under 80% of his usual") also has its own classifiers (XGBoost and
LightGBM); a logistic regression combines them with the grid's answer.
"""
import json
import logging
import math
from pathlib import Path

import catboost as cb
import joblib
import lightgbm as lgb
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet, LinearRegression, LogisticRegression
from sklearn.model_selection import KFold
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

import features

logger = logging.getLogger(__name__)

BASE_MODELS = ["xgboost", "lightgbm", "catboost", "random_forest", "elastic_net"]
GRID = np.arange(0.5, 71.0, 1.0)            # lines 0.5, 1.5, ... 70.5
QUANTILES = [0.1, 0.25, 0.5, 0.75, 0.9]
Z_LEVELS = np.linspace(0.0025, 0.9975, 200)
MU_BINS = [-np.inf, 8, 14, 20, np.inf]      # the shape of the misses differs for low and high scorers
SPREAD_COLS = ["mu", "baseline_pts", "p_l10_std_pts", "p_l20_std_pts", "p_szn_minutes", "p_ewm_minutes",
               "p_l10_std_minutes", "p_szn_fga", "p_szn_fg3a", "p_szn_fta", "p_games_this_season", "t_out_pts",
               "abs_d_net", "p_szn_usg_pct", "p_trend_minutes", "p_team_games_missed"]

XGB_PARAMS = dict(n_estimators=4000, learning_rate=0.03, max_depth=4, min_child_weight=10, subsample=0.8,
                  colsample_bytree=0.6, reg_lambda=5.0, tree_method="hist", n_jobs=-1, random_state=7)
LGB_PARAMS = dict(n_estimators=5000, learning_rate=0.03, num_leaves=31, min_child_samples=50, subsample=0.8,
                  subsample_freq=1, colsample_bytree=0.6, reg_lambda=5.0, n_jobs=-1, verbose=-1, random_state=7)
CAT_PARAMS = dict(iterations=4000, learning_rate=0.06, depth=6, l2_leaf_reg=5, thread_count=-1, verbose=0,
                  random_seed=7, has_time=True)
RF_PARAMS = dict(n_estimators=200, max_depth=18, min_samples_leaf=25, max_features=0.33, max_samples=0.3,
                 n_jobs=-1, random_state=7)
STOP = 150


# ---------------------------------------------------------------- small helpers

def _cat_frame(df: pd.DataFrame, cols: list) -> pd.DataFrame:
    X = df[cols + features.CAT_COLS].copy()
    for c in features.CAT_COLS:
        X[c] = X[c].astype(str)
    return X


def _enet(alpha: float):
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                         ElasticNet(alpha=alpha, l1_ratio=0.5, max_iter=3000, tol=1e-3))


def _logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def grid_from_quantiles(q: np.ndarray) -> np.ndarray:
    """P(under each GRID line) from predicted quantiles (one row per player-game), straight
    lines between the quantiles and gentle tails beyond them."""
    q = np.sort(q, axis=1)
    lo = q[:, 0] - (q[:, 1] - q[:, 0]) * 1.2
    hi = q[:, -1] + (q[:, -1] - q[:, -2]) * 1.2
    xs = np.column_stack([lo, q, hi])
    ps = np.array([0.02] + QUANTILES + [0.98])
    out = np.empty((len(q), len(GRID)))
    for i in range(len(q)):
        x = np.maximum.accumulate(xs[i] + np.arange(xs.shape[1]) * 1e-6)
        out[i] = np.interp(GRID, x, ps, left=0.0, right=1.0)
    return out


def grid_lookup(grid: np.ndarray, lines: np.ndarray) -> np.ndarray:
    """P(scores under each row's line) from each row's grid."""
    idx = np.clip(np.array([features.line_index(x) if x == x else 0 for x in lines]), 0, len(GRID) - 1)
    p = grid[np.arange(len(grid)), idx]
    return np.where(np.isnan(lines), np.nan, p)


def grid_quantile(grid: np.ndarray, level: float) -> np.ndarray:
    """The points total he stays under with chance `level` (e.g. 0.1 = a bad night)."""
    idx = (grid < level).sum(axis=1)
    return np.clip(idx, 0, len(GRID) - 1).astype(float)


# ---------------------------------------------------------------- the points ensemble

class PointsEnsemble:
    def __init__(self, cols: list):
        self.cols = cols
        self.models: dict = {}
        self.iters: dict = {}
        self.enet_alpha = 0.03
        self.weights: dict = {}
        self.intercept = 0.0
        self.spread = None
        self.z_quantiles: dict = {}
        self.quantile_models: dict = {}
        self.dist_mix = 0.5      # share of the spread-model distribution; the rest is quantile regression

    # --- fitting on train, with the validation season for early stopping
    def fit_base(self, tr: pd.DataFrame, va: pd.DataFrame, y: str = "pts") -> pd.DataFrame:
        cols = self.cols
        logger.info("points: xgboost")
        m = xgb.XGBRegressor(**XGB_PARAMS, early_stopping_rounds=STOP, eval_metric="mae")
        m.fit(tr[cols], tr[y], eval_set=[(va[cols], va[y])], verbose=False)
        self.models["xgboost"], self.iters["xgboost"] = m, m.best_iteration + 1

        logger.info("points: lightgbm")
        m = lgb.LGBMRegressor(**LGB_PARAMS)
        m.fit(tr[cols], tr[y], eval_set=[(va[cols], va[y])], eval_metric="l1",
              callbacks=[lgb.early_stopping(STOP, verbose=False)])
        self.models["lightgbm"], self.iters["lightgbm"] = m, m.best_iteration_

        logger.info("points: catboost")
        m = cb.CatBoostRegressor(**CAT_PARAMS, od_type="Iter", od_wait=STOP, eval_metric="MAE")
        m.fit(cb.Pool(_cat_frame(tr, cols), tr[y], cat_features=features.CAT_COLS),
              eval_set=cb.Pool(_cat_frame(va, cols), va[y], cat_features=features.CAT_COLS), use_best_model=True)
        self.models["catboost"], self.iters["catboost"] = m, m.get_best_iteration() + 1

        logger.info("points: random forest")
        m = make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(**RF_PARAMS))
        self.models["random_forest"] = m.fit(tr[cols], tr[y])

        logger.info("points: elastic net")
        best = None
        for alpha in [0.003, 0.03, 0.3]:
            m = _enet(alpha).fit(tr[cols], tr[y])
            err = float(np.mean(np.abs(m.predict(va[cols]) - va[y])))
            if best is None or err < best[0]:
                best = (err, alpha, m)
        self.enet_alpha, self.models["elastic_net"] = best[1], best[2]
        return self.base_predict(va)

    def base_predict(self, df: pd.DataFrame) -> pd.DataFrame:
        X = df[self.cols]
        out = pd.DataFrame(index=df.index)
        for name in BASE_MODELS:
            m = self.models[name]
            if name == "catboost":
                out[name] = m.predict(_cat_frame(df, self.cols))
            elif isinstance(m, lgb.Booster):
                out[name] = m.predict(X)
            else:
                out[name] = m.predict(X)
        return out

    def fit_stack(self, base_va: pd.DataFrame, y: pd.Series) -> None:
        meta = LinearRegression(positive=True).fit(base_va[BASE_MODELS], y)
        self.weights = dict(zip(BASE_MODELS, map(float, meta.coef_)))
        self.intercept = float(meta.intercept_)

    def mean(self, df: pd.DataFrame, base: pd.DataFrame | None = None) -> np.ndarray:
        base = self.base_predict(df) if base is None else base
        mu = self.intercept + sum(base[n].to_numpy() * w for n, w in self.weights.items())
        return np.clip(mu, 0, None)

    # --- the spread and the distribution of misses (fitted on the validation season)
    def _spread_frame(self, df: pd.DataFrame, mu: np.ndarray) -> pd.DataFrame:
        X = df[[c for c in SPREAD_COLS if c != "mu"]].copy()
        X.insert(0, "mu", mu)
        return X

    def fit_spread(self, va: pd.DataFrame, mu: np.ndarray, y: str = "pts") -> None:
        X, err = self._spread_frame(va, mu), np.abs(va[y].to_numpy() - mu)
        params = dict(n_estimators=400, learning_rate=0.03, num_leaves=15, min_child_samples=200, subsample=0.8,
                      subsample_freq=1, n_jobs=-1, verbose=-1, random_state=7)
        # Out-of-fold spreads, so the misses are scaled by spreads that didn't see them.
        oof = np.zeros(len(X))
        for fit_idx, pred_idx in KFold(5, shuffle=True, random_state=7).split(X):
            m = lgb.LGBMRegressor(**params).fit(X.iloc[fit_idx], err[fit_idx])
            oof[pred_idx] = m.predict(X.iloc[pred_idx])
        self.spread = lgb.LGBMRegressor(**params).fit(X, err)
        z = (va[y].to_numpy() - mu) / np.clip(oof, 1.0, None)
        bins = np.digitize(mu, MU_BINS[1:-1])
        self.z_quantiles = {int(b): np.quantile(z[bins == b], Z_LEVELS).tolist() for b in np.unique(bins)}

    def typical_miss(self, df: pd.DataFrame, mu: np.ndarray) -> np.ndarray:
        return np.clip(self.spread.predict(self._spread_frame(df, mu)), 1.0, None)

    def grid_spread(self, df: pd.DataFrame, mu: np.ndarray) -> np.ndarray:
        s = self.typical_miss(df, mu)
        bins = np.digitize(mu, MU_BINS[1:-1])
        out = np.empty((len(df), len(GRID)))
        for b, zq in self.z_quantiles.items():
            rows = bins == b
            z = (GRID[None, :] - mu[rows, None]) / s[rows, None]
            out[rows] = np.interp(z, np.array(zq), Z_LEVELS, left=0.001, right=0.999)
        return out

    # --- quantile regression
    def fit_quantiles(self, tr: pd.DataFrame, va: pd.DataFrame, y: str = "pts") -> None:
        for a in QUANTILES:
            logger.info(f"points: quantile {a:.2f}")
            m = lgb.LGBMRegressor(**{**LGB_PARAMS, "objective": "quantile", "alpha": a})
            m.fit(tr[self.cols], tr[y], eval_set=[(va[self.cols], va[y])], eval_metric="quantile",
                  callbacks=[lgb.early_stopping(STOP, verbose=False)])
            self.quantile_models[a] = m
            self.iters[f"q{a}"] = m.best_iteration_

    def quantiles(self, df: pd.DataFrame) -> np.ndarray:
        return np.column_stack([self.quantile_models[a].predict(df[self.cols]) for a in QUANTILES])

    def grid(self, df: pd.DataFrame, mu: np.ndarray, mix: float | None = None) -> np.ndarray:
        mix = self.dist_mix if mix is None else mix
        g_s = self.grid_spread(df, mu)
        if mix >= 1:
            return g_s
        g_q = grid_from_quantiles(self.quantiles(df))
        g = mix * g_s + (1 - mix) * g_q
        return np.maximum.accumulate(g, axis=1)

    # --- refit everything on all seasons, keeping what the validation season decided
    def refit_all(self, full: pd.DataFrame, y: str = "pts") -> None:
        cols, grow = self.cols, 1.1
        logger.info("points: refitting on every season")
        self.models["xgboost"] = xgb.XGBRegressor(**{**XGB_PARAMS, "n_estimators": int(self.iters["xgboost"] * grow)}
                                                  ).fit(full[cols], full[y], verbose=False)
        self.models["lightgbm"] = lgb.LGBMRegressor(**{**LGB_PARAMS, "n_estimators": int(self.iters["lightgbm"] * grow)}
                                                    ).fit(full[cols], full[y])
        self.models["catboost"] = cb.CatBoostRegressor(**{**CAT_PARAMS, "iterations": int(self.iters["catboost"] * grow)}
                                                       ).fit(cb.Pool(_cat_frame(full, cols), full[y],
                                                                     cat_features=features.CAT_COLS))
        self.models["random_forest"] = make_pipeline(SimpleImputer(strategy="median"),
                                                     RandomForestRegressor(**RF_PARAMS)).fit(full[cols], full[y])
        self.models["elastic_net"] = _enet(self.enet_alpha).fit(full[cols], full[y])
        for a in QUANTILES:
            n = max(int(self.iters[f"q{a}"] * grow), 50)
            self.quantile_models[a] = lgb.LGBMRegressor(**{**LGB_PARAMS, "objective": "quantile", "alpha": a,
                                                          "n_estimators": n}).fit(full[cols], full[y])

    # --- saving and loading
    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        self.models["xgboost"].save_model(folder / "pts_xgboost.json")
        self.models["lightgbm"].booster_.save_model(str(folder / "pts_lightgbm.txt"))
        self.models["catboost"].save_model(str(folder / "pts_catboost.cbm"))
        joblib.dump(self.models["random_forest"], folder / "pts_random_forest.joblib", compress=3)
        joblib.dump(self.models["elastic_net"], folder / "pts_elastic_net.joblib")
        self.spread.booster_.save_model(str(folder / "pts_spread.txt"))
        for a, m in self.quantile_models.items():
            m.booster_.save_model(str(folder / f"pts_q{int(a * 100):02d}.txt"))
        (folder / "pts_ensemble.json").write_text(json.dumps({
            "cols": self.cols, "weights": self.weights, "intercept": self.intercept, "iters": self.iters,
            "enet_alpha": self.enet_alpha, "z_quantiles": self.z_quantiles, "dist_mix": self.dist_mix,
        }, indent=1))

    @classmethod
    def load(cls, folder: Path) -> "PointsEnsemble":
        meta = json.loads((folder / "pts_ensemble.json").read_text())
        self = cls(meta["cols"])
        self.weights, self.intercept, self.iters = meta["weights"], meta["intercept"], meta["iters"]
        self.enet_alpha, self.dist_mix = meta["enet_alpha"], meta["dist_mix"]
        self.z_quantiles = {int(k): v for k, v in meta["z_quantiles"].items()}
        m = xgb.XGBRegressor()
        m.load_model(folder / "pts_xgboost.json")
        self.models["xgboost"] = m
        self.models["lightgbm"] = lgb.Booster(model_file=str(folder / "pts_lightgbm.txt"))
        c = cb.CatBoostRegressor()
        c.load_model(str(folder / "pts_catboost.cbm"))
        self.models["catboost"] = c
        self.models["random_forest"] = joblib.load(folder / "pts_random_forest.joblib")
        self.models["elastic_net"] = joblib.load(folder / "pts_elastic_net.joblib")
        self.spread = _BoosterAsModel(lgb.Booster(model_file=str(folder / "pts_spread.txt")))
        self.quantile_models = {a: _BoosterAsModel(lgb.Booster(model_file=str(folder / f"pts_q{int(a * 100):02d}.txt")))
                                for a in QUANTILES}
        return self


class _BoosterAsModel:
    """A saved LightGBM booster with the .predict the fitted models have."""
    def __init__(self, booster):
        self.booster = booster

    def predict(self, X):
        return self.booster.predict(X)


# ---------------------------------------------------------------- under-performance classifiers

class UnderEnsemble:
    """P(scores under 80% of his usual): XGBoost + LightGBM classifiers + the points grid,
    combined by a logistic regression fitted on the validation season."""

    def __init__(self, cols: list):
        self.cols = cols
        self.xgb = None
        self.lgb = None
        self.iters: dict = {}
        self.meta_coef: list = []
        self.meta_intercept = 0.0

    def fit(self, tr: pd.DataFrame, va: pd.DataFrame, grid_p_va: np.ndarray) -> dict:
        cols = self.cols
        logger.info("under-performance: xgboost")
        self.xgb = xgb.XGBClassifier(**XGB_PARAMS, early_stopping_rounds=STOP, eval_metric="logloss")
        self.xgb.fit(tr[cols], tr["under"], eval_set=[(va[cols], va["under"])], verbose=False)
        self.iters["xgboost"] = self.xgb.best_iteration + 1
        logger.info("under-performance: lightgbm")
        self.lgb = lgb.LGBMClassifier(**LGB_PARAMS)
        self.lgb.fit(tr[cols], tr["under"], eval_set=[(va[cols], va["under"])], eval_metric="binary_logloss",
                     callbacks=[lgb.early_stopping(STOP, verbose=False)])
        self.iters["lightgbm"] = self.lgb.best_iteration_
        parts = self.parts(va, grid_p_va)
        meta = LogisticRegression(C=1.0).fit(_logit(parts.to_numpy()), va["under"])
        self.meta_coef, self.meta_intercept = meta.coef_[0].tolist(), float(meta.intercept_[0])
        return parts

    def parts(self, df: pd.DataFrame, grid_p: np.ndarray) -> pd.DataFrame:
        X = df[self.cols]
        p_lgb = self.lgb.predict(X) if isinstance(self.lgb, _BoosterAsModel) else self.lgb.predict_proba(X)[:, 1]
        return pd.DataFrame({"xgboost": self.xgb.predict_proba(X)[:, 1], "lightgbm": p_lgb, "points_grid": grid_p},
                            index=df.index)

    def combine(self, parts: pd.DataFrame) -> np.ndarray:
        z = self.meta_intercept + _logit(parts.to_numpy()) @ np.array(self.meta_coef)
        return 1 / (1 + np.exp(-z))

    def refit_all(self, full: pd.DataFrame) -> None:
        logger.info("under-performance: refitting on every season")
        self.xgb = xgb.XGBClassifier(**{**XGB_PARAMS, "n_estimators": int(self.iters["xgboost"] * 1.1)}
                                     ).fit(full[self.cols], full["under"], verbose=False)
        self.lgb = lgb.LGBMClassifier(**{**LGB_PARAMS, "n_estimators": int(self.iters["lightgbm"] * 1.1)}
                                      ).fit(full[self.cols], full["under"])

    def save(self, folder: Path) -> None:
        self.xgb.save_model(folder / "under_xgboost.json")
        self.lgb.booster_.save_model(str(folder / "under_lightgbm.txt"))
        (folder / "under_ensemble.json").write_text(json.dumps({
            "cols": self.cols, "iters": self.iters, "meta_coef": self.meta_coef,
            "meta_intercept": self.meta_intercept}, indent=1))

    @classmethod
    def load(cls, folder: Path) -> "UnderEnsemble":
        meta = json.loads((folder / "under_ensemble.json").read_text())
        self = cls(meta["cols"])
        self.iters, self.meta_coef, self.meta_intercept = meta["iters"], meta["meta_coef"], meta["meta_intercept"]
        self.xgb = xgb.XGBClassifier()
        self.xgb.load_model(folder / "under_xgboost.json")
        self.lgb = _BoosterAsModel(lgb.Booster(model_file=str(folder / "under_lightgbm.txt")))
        return self


def under_threshold_line(baseline: np.ndarray) -> np.ndarray:
    """'Under 80% of usual' as a line on the grid: under 0.8 x 14.0 = 11.2 means 11 or fewer."""
    return np.array([math.ceil(features.UNDER_SHARE * b) - 0.5 if b == b else np.nan for b in baseline])
