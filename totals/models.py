"""The models.

1. Regulation total (`TotalEnsemble`): five different models each predict how far the game will land from
   the ratings' expected total; a blend weighs them by how they did on games they had not seen.
       elastic_net   straight-line model, small weights: the statistical baseline
       xgboost       boosted trees
       lightgbm      boosted trees, grown differently
       catboost      boosted trees, a third way
       random_forest hundreds of independent trees, averaged
       poisson       each team's points as a count: its attack x the opponent's defence x pace
2. Winner and margin (`MarginEnsemble`): the same idea for home points minus away points.
3. From a number to a chance (`Spread`): how far off the predictions usually are, plus overtime.
"""
import numpy as np
import pandas as pd
from catboost import CatBoostRegressor
from lightgbm import LGBMRegressor
from scipy.optimize import nnls
from scipy.stats import norm
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import ElasticNet, LogisticRegression, PoissonRegressor, Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBRegressor

from features import feature_cols

TOTAL_MEMBERS = ["elastic_net", "xgboost", "lightgbm", "catboost", "random_forest", "poisson"]
MARGIN_MEMBERS = ["ridge", "xgboost", "lightgbm"]
POINTS = np.arange(0, 401)          # every possible final total


def _linear(model):
    return make_pipeline(SimpleImputer(), StandardScaler(), model)


def _boosted(name: str):
    # Shallow trees, slow learning and strong penalties: NBA totals are mostly noise, and a big model memorises it.
    if name == "xgboost":
        return XGBRegressor(n_estimators=350, learning_rate=0.02, max_depth=3, min_child_weight=40, subsample=0.7,
                            colsample_bytree=0.3, reg_lambda=20, random_state=7, n_jobs=-1)
    if name == "lightgbm":
        return LGBMRegressor(n_estimators=350, learning_rate=0.02, num_leaves=8, min_child_samples=80, subsample=0.7,
                             subsample_freq=1, colsample_bytree=0.3, reg_lambda=20, random_state=7, verbose=-1)
    return CatBoostRegressor(iterations=500, learning_rate=0.03, depth=5, l2_leaf_reg=20, rsm=0.3, random_seed=7,
                             verbose=0, allow_writing_files=False)


def total_cols(g: pd.DataFrame) -> list:
    """Features for the total: both teams added together, since a total doesn't care who is at home."""
    return [c for c in feature_cols(g) if not c.startswith(("h_", "a_", "mu_h", "mu_a"))]


def margin_cols(g: pd.DataFrame) -> list:
    """Features for the margin: home minus away (made by `diffs`), plus the game's setting."""
    keep = ["rest", "b2b", "in4", "in6", "travel_km", "road_trip", "games", "streak", "ew_margin", "szn_margin", "l5_margin",
            "l10_margin", "ew_win", "szn_win", "ew_off", "ew_al_off", "hot_off", "hot_def", "hot_3p", "hot_al_3p", "lu_pts", "lu_eff",
            "lu_on_off", "lu_on_def", "lu_def_events", "lud_pts", "lud_eff", "lud_on_off", "lud_on_def", "lu_pts_vs_l10",
            "lu_eff_vs_l10", "lu_on_off_vs_l10", "lu_on_def_vs_l10", "out_min", "out_pts", "new_out_pts", "new_out_min", "out_top",
            "star_pts", "adj_off", "adj_def", "coach_games"]
    return [c for c in keep if f"h_{c}" in g]


def diffs(g: pd.DataFrame, cols: list) -> pd.DataFrame:
    d = pd.DataFrame({f"d_{c}": g[f"h_{c}"].astype(float) - g[f"a_{c}"].astype(float) for c in cols}, index=g.index)
    for c in ["exp_margin", "home_edge", "playoffs", "neutral", "no_crowd", "altitude", "exp_total"]:
        d[c] = g[c].astype(float)
    return d


def _sides(g: pd.DataFrame) -> pd.DataFrame:
    """Two rows per game, one per team, for the Poisson model. Log scale: effects multiply."""
    out = []
    for me, you, home in [("h", "a", 0.5), ("a", "h", -0.5)]:
        x = pd.DataFrame(index=g.index)
        x["log_exp"] = np.log(g[f"{me}_exp"].astype(float))
        x["home"] = np.where(g["neutral"] == 1, 0, home)
        for c in ["ew_reg", "ew_off", "ew_efg", "ew_ftr", "ew_tov_pct", "ew_oreb_pct", "ew_pace", "hot_3p", "hot_off", "lu_pts", "lu_eff",
                  "lu_pace", "lu_pts_vs_l10", "lu_pace_vs_l10", "lud_used", "new_out_pts", "b2b", "rest", "coach_tot"]:
            x[f"me_{c}"] = g[f"{me}_{c}"].astype(float)
        for c in ["ew_al_reg", "ew_al_off", "ew_al_efg", "ew_al_ftr", "ew_pace", "hot_al_3p", "lu_on_def", "lu_def_events", "lu_pace",
                  "lu_pace_vs_l10", "lud_used", "new_out_min", "b2b", "rest", "coach_tot"]:
            x[f"you_{c}"] = g[f"{you}_{c}"].astype(float)
        for c in ["playoffs", "lg_reg_trend", "lg_surprise8", "lg_surprise30", "exp_margin_abs", "series_surprise", "altitude"]:
            x[c] = g[c].astype(float)
        out.append(x)
    return pd.concat(out, keys=["h", "a"])


def stack_weights(P: np.ndarray, y: np.ndarray, pull: float = 0.15) -> np.ndarray:
    """Blend weights (never negative, adding up to 1) that best fit `y`, pulled towards equal weights:
    the models are so alike that a free fit would mostly chase noise."""
    n = P.shape[1]
    scale = np.sqrt(pull * len(y)) * P.std()
    A = np.vstack([P, scale * np.eye(n), 1e4 * np.ones(n)])
    b = np.concatenate([y, np.full(n, scale / n), [1e4]])
    w, _ = nnls(A, b)
    return w / w.sum()


class TotalEnsemble:
    def fit(self, g: pd.DataFrame) -> "TotalEnsemble":
        self.cols = total_cols(g)
        X, y = g[self.cols].astype(float), g["reg_total"] - g["exp_total"]
        self.models = {
            "elastic_net": _linear(ElasticNet(alpha=0.4, l1_ratio=0.5, max_iter=5000)).fit(X, y),
            **{n: _boosted(n).fit(X, y) for n in ["xgboost", "lightgbm", "catboost"]},
            "random_forest": make_pipeline(SimpleImputer(), RandomForestRegressor(
                300, min_samples_leaf=20, max_features=0.2, n_jobs=-1, random_state=7)).fit(X, y)}
        sides = _sides(g)
        self.poisson = _linear(PoissonRegressor(alpha=0.05, max_iter=500)).fit(
            sides, np.concatenate([g["h_reg"], g["a_reg"]]))
        return self

    def predict(self, g: pd.DataFrame) -> pd.DataFrame:
        """Each member's regulation total (columns TOTAL_MEMBERS)."""
        X = g[self.cols].astype(float)
        out = pd.DataFrame({n: m.predict(X) + g["exp_total"] for n, m in self.models.items()}, index=g.index)
        p = self.poisson.predict(_sides(g))
        out["poisson"] = p[:len(g)] + p[len(g):]
        return out[TOTAL_MEMBERS]

    def contributions(self, g: pd.DataFrame) -> pd.DataFrame:
        """Points each feature added to or took off the total (SHAP values, average of two tree models)."""
        import xgboost as xgb
        X = g[self.cols].astype(float)
        a = self.models["lightgbm"].predict(X, pred_contrib=True)[:, :-1]
        b = self.models["xgboost"].get_booster().predict(xgb.DMatrix(X), pred_contribs=True)[:, :-1]
        return pd.DataFrame((a + b) / 2, columns=self.cols, index=g.index)


class MarginEnsemble:
    def fit(self, g: pd.DataFrame) -> "MarginEnsemble":
        self.cols = margin_cols(g)
        X, y = diffs(g, self.cols), g["final_margin"] - g["exp_margin"]
        self.models = {"ridge": _linear(Ridge(alpha=2000)).fit(X, y),
                       **{n: _boosted(n).fit(X, y) for n in ["xgboost", "lightgbm"]}}
        return self

    def predict(self, g: pd.DataFrame) -> pd.DataFrame:
        X = diffs(g, self.cols)
        return pd.DataFrame({n: m.predict(X) + g["exp_margin"] for n, m in self.models.items()}, index=g.index)


class Spread:
    """Turns an expected total into a chance for any line.

    The misses in regulation follow a normal bell curve, but wider than the Poisson one (the spread is
    measured, not assumed). On top sits overtime: more likely in close games, worth about 22 points a time."""

    def fit(self, reg_pred, g: pd.DataFrame) -> "Spread":
        e = g["reg_total"].to_numpy() - np.asarray(reg_pred)
        # The spread grows a little with the total; two numbers are enough.
        z = np.column_stack([np.ones(len(e)), (np.asarray(reg_pred) - 222) / 10])
        self.sd_coef = np.linalg.lstsq(z, np.abs(e) * np.sqrt(np.pi / 2), rcond=None)[0]
        self.scale = float(np.sqrt(np.mean((e / self.sd(reg_pred)) ** 2)))
        ot = (g["ot_periods"] > 0).astype(int)
        self.ot = LogisticRegression(C=1.0).fit(g[["exp_margin_abs"]].to_numpy(float), ot)
        extra = (g["final_total"] - g["reg_total"])[ot == 1]
        self.ot_mean, self.ot_sd = float(extra.mean()), float(extra.std())
        return self

    def sd(self, reg_pred) -> np.ndarray:
        s = self.sd_coef[0] + self.sd_coef[1] * (np.asarray(reg_pred, float) - 222) / 10
        return np.clip(s, 13, 23) * getattr(self, "scale", 1.0)

    def p_ot(self, margin_abs) -> np.ndarray:
        return self.ot.predict_proba(np.asarray(margin_abs, float).reshape(-1, 1))[:, 1]

    def final_mean(self, reg_pred, margin_abs) -> np.ndarray:
        return np.asarray(reg_pred, float) + self.p_ot(margin_abs) * self.ot_mean

    def pmf(self, reg_pred, margin_abs) -> np.ndarray:
        """Chance of every final total 0..400, one row per game (overtime included)."""
        mu, sd, q = (np.asarray(x, float)[:, None] for x in (reg_pred, self.sd(reg_pred), self.p_ot(margin_abs)))
        edges = np.append(POINTS - 0.5, POINTS[-1] + 0.5)[None, :]
        reg = np.diff(norm.cdf((edges - mu) / sd), axis=1)
        ot = np.diff(norm.cdf((edges - mu - self.ot_mean) / np.sqrt(sd ** 2 + self.ot_sd ** 2)), axis=1)
        p = (1 - q) * reg + q * ot
        return p / p.sum(axis=1, keepdims=True)


def over_under(pmf: np.ndarray, line) -> tuple[np.ndarray, np.ndarray]:
    """(chance over, chance under) a line, leaving out an exact tie: that is a push, the stake comes back."""
    line = np.asarray(line, float)[:, None]
    over = np.where(POINTS[None, :] > line, pmf, 0).sum(axis=1)
    under = np.where(POINTS[None, :] < line, pmf, 0).sum(axis=1)
    tot = over + under
    return over / tot, under / tot


def quantile(pmf: np.ndarray, q: float) -> np.ndarray:
    return POINTS[(pmf.cumsum(axis=1) >= q).argmax(axis=1)]
