"""Turns games into model inputs: one row per game, everything known BEFORE tip-off.

The one rule: a game's features only use games played before it. Averages are shifted by one game,
so the model never sees the result it is predicting ("leakage").

What is predicted is REGULATION points (four quarters). Overtime adds about 20 points by luck, so it
is taken out of every score, average and target, and only added back at the very end as a chance
(models.py), because a bookmaker's total does count it.

Feature groups (see GROUPS):
    ratings     opponent-adjusted offence, defence and pace, and the total they imply
    form        each team's recent scoring, shooting, pace, hot/cold, streaks
    matchup     one team's offence against the other's defence, by type of point
    players     who is available, what they usually produce, who is out
    schedule    rest, back-to-backs, travel, altitude, day of week, tip-off time, season stage
    coaches     how fast / high-scoring each coach's teams have been, new coach
    referees    how their games usually go
    history     head to head, playoff series so far
    league      how high-scoring the league is right now
"""
import logging
import math

import numpy as np
import pandas as pd

import db
from paths import COACHES_CSV

logger = logging.getLogger(__name__)

# Team stats that are averaged. All per 48 minutes (overtime removed) or per possession.
STATS = ["reg", "h1", "pace", "off", "efg", "fg3a_rate", "fg3_pct", "fg2_pct", "ftr", "ft_pct", "tov_pct", "oreb_pct",
         "ast_rate", "paint", "fb", "second", "stl", "blk", "pf"]
ALLOWED = ["reg", "off", "efg", "fg3a_rate", "fg3_pct", "fg2_pct", "ftr", "tov_pct", "oreb_pct", "paint", "fb", "second"]
SHORT = ["reg", "pace", "off", "efg", "fg3_pct"]
# Arena coordinates and hours behind US Eastern: for travel distance and body clock.
ARENAS = {
    "ATL": (33.76, -84.40, 0), "BOS": (42.37, -71.06, 0), "BKN": (40.68, -73.98, 0), "CHA": (35.23, -80.84, 0),
    "CHI": (41.88, -87.67, 1), "CLE": (41.50, -81.69, 0), "DAL": (32.79, -96.81, 1), "DEN": (39.75, -105.01, 2),
    "DET": (42.34, -83.06, 0), "GSW": (37.77, -122.39, 3), "HOU": (29.75, -95.36, 1), "IND": (39.76, -86.16, 0),
    "LAC": (33.94, -118.34, 3), "LAL": (34.04, -118.27, 3), "MEM": (35.14, -90.05, 1), "MIA": (25.78, -80.19, 0),
    "MIL": (43.05, -87.92, 1), "MIN": (44.98, -93.28, 1), "NOP": (29.95, -90.08, 1), "NYK": (40.75, -73.99, 0),
    "OKC": (35.46, -97.52, 1), "ORL": (28.54, -81.38, 0), "PHI": (39.90, -75.17, 0), "PHX": (33.45, -112.07, 2),
    "POR": (45.53, -122.67, 3), "SAC": (38.58, -121.50, 3), "SAS": (29.43, -98.44, 1), "TOR": (43.64, -79.38, 0),
    "UTA": (40.77, -111.90, 2), "WAS": (38.90, -77.02, 0)}
# A rotation player: at least this many minutes a game lately. Below it, whether someone plays depends
# on whether the game is a blowout, which would leak the result.
ROTATION_MINUTES = 12
# Not seen for more than this many team games: he's no longer part of the picture.
MAX_MISSED = 15
SOURCES = ["accuscore", "numberfire", "teamrankings"]   # prediction sites, not bookmakers


# ------------------------------------------------------------------ reading
def read_games() -> pd.DataFrame:
    """One row per team per played game, overtime removed."""
    t = db.read_sql("""
        SELECT t.team_id, t.game_id, t.season, t.season_type, t.game_date, t.team_abbreviation AS team,
               t.opponent_abbreviation AS opp, CASE WHEN c.home_team_id = t.team_id THEN 1 ELSE 0 END AS is_home, t.pts, t.minutes,
               t.fga, t.fgm, t.fg3a, t.fg3m, t.fta, t.ftm, t.ast, t.stl, t.blk, t.pf, t.pace, t.off_rating AS [off],
               t.efg_pct AS efg, t.tm_tov_pct AS tov_pct, t.oreb_pct,
               s.pts_paint, s.pts_fb, s.pts_2nd_chance,
               g.home_reg_pts, g.away_reg_pts, g.home_h1_pts, g.away_h1_pts, g.home_pts, g.away_pts, g.ot_periods
        FROM dbo.team_game_log AS t
        JOIN dbo.schedule AS c ON c.game_id = t.game_id      -- on neutral courts the log calls both teams "away"
        LEFT JOIN dbo.team_game_scoring AS s ON s.team_id = t.team_id AND s.game_id = t.game_id
        LEFT JOIN tot.game_score AS g ON g.game_id = t.game_id AND g.home_reg_pts IS NOT NULL
        WHERE t.season_type IN ('Regular Season', 'Playoffs')""")
    t["game_date"] = pd.to_datetime(t["game_date"])
    home = t["is_home"] == 1
    t["final"] = np.where(home, t["home_pts"], t["away_pts"])
    t["reg"] = np.where(home, t["home_reg_pts"], t["away_reg_pts"])
    t["h1"] = np.where(home, t["home_h1_pts"], t["away_h1_pts"])
    # No ESPN score (4 games in 2020): estimate overtime from the minutes played.
    ot = t["ot_periods"].fillna(((t["minutes"] - 48) / 5).round().clip(lower=0))
    share = 48 / (48 + 5 * ot)
    t["reg"] = t["reg"].fillna(t["pts"] * share)
    t["final"] = t["final"].fillna(t["pts"])
    t["ot_periods"] = ot
    # A half-loaded box score (its points don't add up to the real final score) keeps its points only.
    bad = t["pts"] != t["final"]
    if bad.any():
        logger.warning(f"{int(bad.sum())} team rows don't match the final score; box score ignored: "
                       f"{sorted(t.loc[bad, 'game_id'].unique())}")
    poss = t["pace"] * (48 + 5 * ot) / 48
    fg2a = t["fga"] - t["fg3a"]
    t["fg3a_rate"], t["fg3_pct"] = t["fg3a"] / t["fga"], t["fg3m"] / t["fg3a"].where(t["fg3a"] > 0)
    t["fg2_pct"], t["ftr"] = (t["fgm"] - t["fg3m"]) / fg2a, t["fta"] / t["fga"]
    t["ft_pct"], t["ast_rate"] = t["ftm"] / t["fta"].where(t["fta"] > 0), t["ast"] / t["fgm"]
    t["paint"], t["fb"], t["second"] = (100 * t[c] / poss for c in ["pts_paint", "pts_fb", "pts_2nd_chance"])
    for c in ["stl", "blk", "pf"]:
        t[c] = t[c] * share
    t.loc[bad, [c for c in STATS if c not in ("reg", "h1")]] = np.nan
    keep = ["team_id", "game_id", "season", "season_type", "game_date", "team", "opp", "is_home", "final", "ot_periods"]
    return t[keep + STATS]


def read_schedule() -> pd.DataFrame:
    s = db.read_sql("""
        SELECT s.game_id, s.season, s.game_date, s.game_datetime_est AS tip, s.game_label, s.arena_city,
               s.home_team_id, s.home_team_tricode AS home, s.away_team_id, s.away_team_tricode AS away,
               CAST(g.neutral_site AS INT) AS neutral
        FROM dbo.schedule AS s LEFT JOIN tot.game_score AS g ON g.game_id = s.game_id
        WHERE s.game_id LIKE '00[24]%' AND s.home_team_id IN (SELECT team_id FROM dbo.team)
          AND s.away_team_id IN (SELECT team_id FROM dbo.team)""")
    s["game_date"], s["tip"] = pd.to_datetime(s["game_date"]), pd.to_datetime(s["tip"])
    return s


def read_odds() -> pd.DataFrame:
    """The bookmakers' consensus per game: the median across books, so one odd number can't move it."""
    o = db.read_sql("SELECT * FROM tot.odds")
    o = o[~o["provider"].isin(SOURCES)]
    o.loc[~o["total"].between(170, 280), "total"] = np.nan
    o.loc[~o["total_open"].between(170, 280), "total_open"] = np.nan
    o.loc[o["home_spread"].abs() > 30, "home_spread"] = np.nan
    # Prices only from books whose total equals the consensus (elsewhere they belong to another line).
    med = o.groupby("game_id")["total"].transform("median")
    for c in ["over_odds", "under_odds"]:
        o.loc[(o["total"] != med) | ~o[c].between(1.6, 2.4), c] = np.nan
    g = o.groupby("game_id")[["total", "home_spread", "over_odds", "under_odds", "home_ml", "away_ml", "total_open",
                              "home_spread_open"]].median()
    g["books"] = o.groupby("game_id")["total"].count()
    # Chance of winning implied by the prices, with the bookmaker's margin removed.
    h, a = 1 / g["home_ml"], 1 / g["away_ml"]
    g["mkt_home_win"] = (h / (h + a)).where((h + a).between(1.0, 1.15))
    return g.rename(columns={"total": "line", "total_open": "line_open", "home_spread": "spread",
                             "home_spread_open": "spread_open"}).reset_index()


def read_players() -> pd.DataFrame:
    p = db.read_sql("""SELECT player_id, player, game_id, season, game_date, team_id, minutes, pts, fga, fta, tov, oreb, ast, stl, blk,
                              off_rating, def_rating, usg_pct, pace FROM tot.player_game WHERE minutes > 0""")
    p["game_date"] = pd.to_datetime(p["game_date"])
    return p


def read_officials() -> pd.DataFrame:
    return db.read_sql("SELECT game_id, official FROM tot.official")


# ------------------------------------------------------------------ helpers
def _roll(df, key, cols, window, prefix, min_periods=3):
    prev = df.groupby(key)[cols].shift(1)
    return (prev.groupby(df[key]).rolling(window, min_periods=min(min_periods, window)).mean()
            .reset_index(level=0, drop=True).sort_index().add_prefix(prefix))


def _ewm(df, key, cols, halflife, prefix, min_periods=1):
    prev = df.groupby(key)[cols].shift(1)
    return (prev.groupby(df[key]).ewm(halflife=halflife, min_periods=min_periods, ignore_na=True).mean()
            .reset_index(level=0, drop=True).sort_index().add_prefix(prefix))


def _to_date(df, keys, cols, prefix):
    v, by = df[cols], [df[k] for k in keys]
    sums = v.fillna(0).groupby(by).cumsum() - v.fillna(0)
    n = v.notna().astype(int).groupby(by).cumsum() - v.notna().astype(int)
    return (sums / n.where(n > 0)).add_prefix(prefix)


def _shrunk(df, key, col, k) -> pd.Series:
    """Average of `col` in the key's earlier games, pulled towards 0 when there are few (k = "worth k games")."""
    v = df[col].fillna(0)
    n = df[col].notna().astype(int)
    by = df[key]
    return (v.groupby(by).cumsum() - v) / (n.groupby(by).cumsum() - n + k)


def _streak(s: pd.Series) -> pd.Series:
    out, cur = np.zeros(len(s)), 0
    for i, w in enumerate(s.to_numpy()):
        out[i] = cur
        if w == 1:
            cur = max(cur, 0) + 1
        elif w == 0:
            cur = min(cur, 0) - 1
    return pd.Series(out, index=s.index)


def _km(a, b) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


# ------------------------------------------------------------------ ratings
def adjusted_ratings(t: pd.DataFrame, halflife_days: float = 45, ridge: float = 4.0) -> pd.DataFrame:
    """Each team's offence, defence and pace, corrected for who they played and where.

    On every game date, a ridge regression on all earlier games: a team's points per 100 possessions
    = league average + its offence + the opponent's defence + home edge. Recent games weigh more, and
    everyone is pulled towards average until the evidence says otherwise. Off-season days count a third,
    so last season still informs October. Returns one row per team per date, as of that morning."""
    t = t.dropna(subset=["off", "pace"]).sort_values("game_date")
    teams = sorted(t["team"].unique())
    idx = {x: i for i, x in enumerate(teams)}
    n = len(teams)
    dates = np.sort(t["game_date"].unique())
    # A clock that runs slowly in the off-season.
    gaps = np.diff(dates) / np.timedelta64(1, "D")
    clock = dict(zip(dates, np.concatenate([[0], np.cumsum(np.where(gaps > 30, 30 + (gaps - 30) / 3, gaps))])))
    a, b = t["team"].map(idx).to_numpy(), t["opp"].map(idx).to_numpy()
    home = np.where(t["is_home"] == 1, 0.5, -0.5)
    X = np.zeros((len(t), 2 * n + 2))
    rows = np.arange(len(t))
    X[rows, a], X[rows, n + b], X[:, -2], X[:, -1] = 1, 1, home, 1
    h1 = t[t["is_home"] == 1]
    P = np.zeros((len(h1), n + 1))
    pr = np.arange(len(h1))
    P[pr, h1["team"].map(idx)], P[pr, h1["opp"].map(idx)], P[:, -1] = 1, 1, 1
    tc, hc = t["game_date"].map(clock).to_numpy(), h1["game_date"].map(clock).to_numpy()
    y, yp = t["off"].to_numpy(float), h1["pace"].to_numpy(float)
    out = []
    # One extra date at the end: ratings for games not played yet.
    for d in list(dates[1:]) + [None]:
        now = clock[d] if d is not None else clock[dates[-1]] + 1
        m = np.searchsorted(tc, now - 1e-9)
        lo = np.searchsorted(tc, now - 6 * halflife_days)
        w = 0.5 ** ((now - tc[lo:m]) / halflife_days)
        A = X[lo:m]
        pen = np.diag([ridge] * (2 * n) + [1.0, 1e-6])
        beta = np.linalg.solve(A.T @ (A * w[:, None]) + pen, A.T @ (w * y[lo:m]))
        m, lo = np.searchsorted(hc, now - 1e-9), np.searchsorted(hc, now - 6 * halflife_days)
        w = 0.5 ** ((now - hc[lo:m]) / halflife_days)
        A = P[lo:m]
        bp = np.linalg.solve(A.T @ (A * w[:, None]) + np.diag([ridge / 2] * n + [1e-6]), A.T @ (w * yp[lo:m]))
        out.append(pd.DataFrame({"game_date": pd.NaT if d is None else pd.Timestamp(d), "team": teams,
                                 "adj_off": beta[:n], "adj_def": beta[n:2 * n], "adj_pace": bp[:n],
                                 "lg_off": beta[-1], "lg_pace": bp[-1], "home_edge": beta[-2]}))
    return pd.concat(out, ignore_index=True)


# ------------------------------------------------------------------ players
def player_values(p: pd.DataFrame) -> pd.DataFrame:
    """What each player usually gives, going into every game (plus one row 'after his latest game')."""
    p = p.sort_values(["game_date", "game_id", "player_id"]).reset_index(drop=True)
    p["used"] = p["fga"] + 0.44 * p["fta"] + p["tov"]            # possessions he finishes
    p["w_off"], p["w_def"], p["w_pace"] = (p[c] * p["minutes"] for c in ["off_rating", "def_rating", "pace"])
    cols = ["minutes", "pts", "used", "stl", "blk", "w_off", "w_def", "w_pace"]
    # The averages *including* each game, then read "as of" a later date: works for games he missed too.
    e = p[["player_id"]].join(p.groupby("player_id")[cols].ewm(halflife=12).mean()
                              .reset_index(level=0, drop=True).sort_index())
    n = p.groupby("player_id").cumcount() + 1
    lg_off = (p["w_off"].groupby(p["season"]).transform("sum") / p["minutes"].groupby(p["season"]).transform("sum"))
    lg_ppp = p["pts"].groupby(p["season"]).transform("sum") / p["used"].groupby(p["season"]).transform("sum")
    trust = n / (n + 25)
    out = p[["player_id", "player", "game_id", "season", "team_id", "game_date"]].copy()
    out["v_min"] = p.groupby("player_id")["minutes"].ewm(halflife=5).mean().reset_index(level=0, drop=True).sort_index()
    m = e["minutes"]
    out["v_pts"] = 36 * e["pts"] / m
    out["v_used"] = 36 * e["used"] / m
    out["v_eff"] = trust * (e["pts"] / e["used"].where(e["used"] > 0) - lg_ppp)
    out["v_def_events"] = 36 * (e["stl"] + e["blk"]) / m
    out["v_on_off"] = trust * (e["w_off"] / m - lg_off)          # team scoring with him on court
    out["v_on_def"] = trust * (e["w_def"] / m - lg_off)          # team conceding with him on court
    out["v_pace"] = e["w_pace"] / m
    return out


VALUE_COLS = ["v_pts", "v_used", "v_eff", "v_def_events", "v_on_off", "v_on_def", "v_pace"]


def lineup_features(values: pd.DataFrame, grid: pd.DataFrame, status: pd.DataFrame | None = None,
                    late_news: bool = True) -> tuple:
    """For each team-game in `grid` (team_id, game_id, season, game_date, is_upcoming): the strength of
    the rotation available that night, and what is missing.

    Past games: a rotation player who didn't play was out. Upcoming: `status` has each listed player's
    chance of playing (from the injury report); anyone who missed the last two games counts as out.
    `late_news=False`: past games only know who missed the PREVIOUS game, as if predicting the day before
    without an injury report. Used to test how much of the model's edge is really just injury news."""
    grid = grid.sort_values(["team_id", "game_date", "game_id"]).reset_index(drop=True)
    grid["no"] = grid.groupby(["team_id", "season"]).cumcount()
    app = values.merge(grid[["team_id", "game_id", "no"]], on=["team_id", "game_id"])
    app = app.sort_values(["player_id", "game_date"])
    # Each appearance "covers" the team games after it, until his next appearance for anyone (max 15).
    nxt = app.groupby("player_id")[["no", "team_id", "season"]].shift(-1)
    same = (nxt["team_id"] == app["team_id"]) & (nxt["season"] == app["season"])
    span = np.where(same, nxt["no"] - app["no"], np.where(nxt["no"].isna(), MAX_MISSED, 0))
    # Traded or season over: he stops being a candidate straight away. Still here: up to MAX_MISSED games.
    app["span"] = np.minimum(span, MAX_MISSED).astype(int)
    rep = app.loc[app.index.repeat(app["span"])].copy()
    rep["k"] = rep.groupby(level=0).cumcount() + 1
    rep["no"] = rep["no"] + rep["k"]
    rep = rep[["player_id", "player", "team_id", "season", "no", "k", "v_min"] + VALUE_COLS]
    cand = rep.merge(grid[["team_id", "season", "no", "game_id", "game_date", "is_upcoming"]],
                     on=["team_id", "season", "no"])
    # First game for a new team (or of the season): use his values from before it.
    first = app[~((app.groupby("player_id")["team_id"].shift(1) == app["team_id"])
                  & (app.groupby("player_id")["season"].shift(1) == app["season"]))]
    prev = app.groupby("player_id")[["v_min"] + VALUE_COLS].shift(1).loc[first.index]
    new = first[["player_id", "player", "team_id", "season", "no", "game_id", "game_date"]].join(prev).dropna(subset=["v_min"])
    new = new.assign(k=1, is_upcoming=0)
    cand = pd.concat([cand, new], ignore_index=True)
    played = values[["player_id", "game_id"]].assign(played=1.0)
    cand = cand.merge(played, on=["player_id", "game_id"], how="left")
    cand["avail"] = cand["played"].fillna(0.0)
    up = cand["is_upcoming"] == 1
    # Games ahead of the next one inflate k: count from the first upcoming game instead.
    first_up = grid[grid["is_upcoming"] == 1].groupby("team_id")["no"].min()
    missed = cand["k"] - 1 - (cand["no"] - cand["team_id"].map(first_up)).clip(lower=0).fillna(0)
    cand["missed"] = missed
    if not late_news:
        cand["avail"] = (missed < 1).astype(float)
    cand.loc[up, "avail"] = np.where(missed[up] >= 2, 0.0, 1.0)
    if status is not None and up.any():
        s = cand.loc[up, ["player_id", "game_id"]].merge(status, on=["player_id", "game_id"], how="left")["p_play"]
        s.index = cand.index[up]
        # On the report: use it. Not on it, though he missed games: probably back, or out of the rotation.
        cand.loc[up, "avail"] = s.fillna(cand.loc[up, "avail"].where(missed[up] < 2, 0.35))
    c = cand[cand["v_min"] >= ROTATION_MINUTES].copy()

    c["m"] = c["v_min"] * c["avail"]
    c["out_w"] = c["v_min"] * (1 - c["avail"])
    # Just out: played the last game, so the team's averages still include him.
    c["new_out"] = c["out_w"].where(c["missed"] <= 1, 0)
    agg = {"lu_min": ("m", "sum"), "lu_n": ("avail", "sum"), "out_min": ("out_w", "sum"), "new_out_min": ("new_out", "sum")}
    for v in VALUE_COLS:
        c[f"m_{v}"], c[f"o_{v}"] = c["m"] * c[v], c["out_w"] * c[v]
        agg[f"m_{v}"], agg[f"o_{v}"] = (f"m_{v}", "sum"), (f"o_{v}", "sum")
    c["out_pts1"] = (1 - c["avail"]) * c["v_pts"] * c["v_min"] / 36
    c["new_out_pts1"] = c["out_pts1"].where(c["missed"] <= 1, 0)
    c["star_pts"] = c["avail"] * c["v_pts"] * c["v_min"] / 36
    agg |= {"out_pts": ("out_pts1", "sum"), "new_out_pts": ("new_out_pts1", "sum"), "out_top": ("out_pts1", "max"),
            "star_pts": ("star_pts", "max")}
    g = c.groupby(["team_id", "game_id"]).agg(**agg).reset_index()
    for v in VALUE_COLS:
        # Average over the available rotation, weighted by minutes; and how that differs from everyone fit.
        g[f"lu_{v[2:]}"] = g[f"m_{v}"] / g["lu_min"].where(g["lu_min"] > 0)
        full = (g[f"m_{v}"] + g[f"o_{v}"]) / (g["lu_min"] + g["out_min"]).where(lambda x: x > 0)
        g[f"lud_{v[2:]}"] = g[f"lu_{v[2:]}"] - full
    g = g.drop(columns=[x for x in g.columns if x.startswith(("m_v_", "o_v_"))])
    g = grid[["team_id", "game_id", "game_date"]].merge(g, on=["team_id", "game_id"], how="left")
    # Tonight's line-up against the ones that produced the team's recent averages.
    for v in ["lu_pts", "lu_eff", "lu_on_off", "lu_on_def", "lu_pace", "out_min"]:
        g[f"{v}_vs_l10"] = g[v] - _roll(g.sort_values(["game_date", "game_id"]), "team_id", [v], 10, "").reindex(g.index)[v]
    who = c.loc[c["is_upcoming"] == 1, ["game_id", "team_id", "player_id", "player", "v_min", "v_pts", "avail", "missed"]]
    return g.drop(columns="game_date"), who


# ------------------------------------------------------------------ everything together
def build(upcoming: pd.DataFrame | None = None, status: pd.DataFrame | None = None, late_news: bool = True) -> tuple:
    """One row per game (home team's view, `h_` / `a_` prefixes). `upcoming`: rows from read_schedule()
    not played yet (all of them from today on, so rest days are right), which get the same features.
    Returns the games and the rotation players of the upcoming ones."""
    t, sched = read_games(), read_schedule()
    t["is_upcoming"] = 0
    if upcoming is not None and len(upcoming):
        up = upcoming[~upcoming["game_id"].isin(t["game_id"])]
        rows = []
        for g in up.itertuples():
            typ = "Playoffs" if g.game_id.startswith("004") else "Regular Season"
            for tid, tm, op, h in [(g.home_team_id, g.home, g.away, 1), (g.away_team_id, g.away, g.home, 0)]:
                rows.append(dict(team_id=tid, game_id=g.game_id, season=g.season, season_type=typ, game_date=g.game_date,
                                 team=tm, opp=op, is_home=h, is_upcoming=1))
        if rows:
            t = t[t["game_date"] < upcoming["game_date"].min()]
            t = pd.concat([t, pd.DataFrame(rows)], ignore_index=True)
    t = t.sort_values(["game_date", "game_id", "team_id"]).reset_index(drop=True)

    # League level: the last 150 games, as of each morning (so today's other games don't count).
    lg_cols = ["reg", "h1", "pace", "off", "efg", "fg3a_rate", "fg3_pct", "fg2_pct", "ftr", "ft_pct", "tov_pct", "oreb_pct",
               "ast_rate", "paint", "fb", "second", "stl", "blk", "pf"]
    daily = t.groupby("game_date")[lg_cols].agg(["sum", "count"]).shift(1)
    lg = pd.DataFrame({c: (daily[c]["sum"].rolling(45, min_periods=1).sum() / daily[c]["count"].rolling(45, min_periods=1).sum())
                       for c in lg_cols})
    lg14 = daily["reg"]["sum"].rolling(14, min_periods=3).sum() / daily["reg"]["count"].rolling(14, min_periods=3).sum()
    L = lg.reindex(t["game_date"]).reset_index(drop=True)

    # What the opponent did in the same game = what this team allowed.
    opp = t[["game_id", "team_id"] + ALLOWED].rename(columns={"team_id": "opp_id", **{c: f"al_{c}" for c in ALLOWED}})
    t = t.merge(opp, on="game_id")
    t = t[t["team_id"] != t["opp_id"]].sort_values(["game_date", "game_id", "team_id"]).reset_index(drop=True)
    # Measured against the league at the time, so 2018 and 2026 are comparable.
    raw = t.copy()
    for c in STATS:
        t[c] = t[c] - L[c]
    for c in ALLOWED:
        t[f"al_{c}"] = t[f"al_{c}"] - L[c]
    t["win"] = np.where(t["final"].isna(), np.nan, 0.0)
    fin = raw.groupby("game_id")["final"].transform("sum") - raw["final"]
    t.loc[t["final"].notna(), "win"] = (raw["final"] > fin).astype(float)
    t["tot"] = t["reg"] + t["al_reg"]
    t["margin"] = t["reg"] - t["al_reg"]

    odds = read_odds()
    t = t.merge(odds[["game_id", "line"]], on="game_id", how="left")
    final_total = raw["final"] + fin
    t["vs_line"] = final_total - t["line"]                       # over (+) or under (-) the bookmaker's total
    t["over"] = np.where(t["vs_line"].isna(), np.nan, (t["vs_line"] > 0).astype(float))

    cols = STATS + [f"al_{c}" for c in ALLOWED] + ["win", "tot", "margin"]
    f = pd.concat([
        _roll(t, "team_id", ["reg", "al_reg", "off", "al_off", "pace", "tot"], 3, "l3_", 2),
        _roll(t, "team_id", [c for c in SHORT] + ["al_reg", "al_off", "al_efg", "al_fg3_pct", "tot", "win", "margin"], 5, "l5_"),
        _ewm(t, "team_id", cols, 10, "ew_", 3),                   # weighted: 10 games ago counts half
        _roll(t, "team_id", cols, 10, "l10_"),
        _to_date(t, ["team_id", "season"], cols, "szn_"),
        _roll(t, "team_id", ["over", "vs_line"], 10, "l10_"),
        _roll(t.assign(sd_tot=t["tot"]), "team_id", ["sd_tot"], 10, "x_"),
    ], axis=1).drop(columns="x_sd_tot")
    prev_tot = t.groupby("team_id")["tot"].shift(1).groupby(t["team_id"]).ffill()
    f["sd20_tot"] = prev_tot.groupby(t["team_id"]).rolling(20, min_periods=6).std().reset_index(level=0, drop=True).sort_index()
    # Hot and cold: lately against the season. Shooting luck fades, so the models can learn to fade it.
    f["hot_off"] = f["l5_off"] - f["szn_off"]
    f["hot_def"] = f["szn_al_off"] - f["l5_al_off"]
    f["hot_3p"] = f["l5_fg3_pct"] - f["szn_fg3_pct"]
    f["hot_al_3p"] = f["l5_al_fg3_pct"] - f["szn_al_fg3_pct"]
    f["hot_tot"] = f["l5_tot"] - f["szn_tot"]
    f["hot_pace"] = f["l5_pace"] - f["szn_pace"]
    f["last_tot"], f["last_margin"] = prev_tot, t.groupby("team_id")["margin"].shift(1).groupby(t["team_id"]).ffill()
    f["streak"] = t.groupby("team_id", group_keys=False)["win"].apply(_streak)
    f["over_streak"] = t.groupby("team_id", group_keys=False)["over"].apply(_streak)
    f["games"] = t.groupby(["team_id", "season"]).cumcount()

    # --- schedule: rest, density, travel
    d = t["game_date"]
    f["rest"] = (d - t.groupby("team_id")["game_date"].shift(1)).dt.days.clip(upper=7).fillna(7)
    f["b2b"] = (f["rest"] == 1).astype(int)
    f["in4"] = ((d - t.groupby("team_id")["game_date"].shift(2)).dt.days <= 3).astype(int)      # 3rd game in 4 nights
    f["in6"] = ((d - t.groupby("team_id")["game_date"].shift(3)).dt.days <= 5).astype(int)      # 4th in 6
    neutral = sched.set_index("game_id")["neutral"].reindex(t["game_id"]).fillna(0).to_numpy()
    at = np.where(t["is_home"] == 1, t["team"], t["opp"])
    prev_at = pd.Series(at, index=t.index).groupby(t["team_id"]).shift(1)
    f["travel_km"] = [0 if pd.isna(p) or n or r >= 7 else _km(ARENAS[p], ARENAS[c]) for p, c, n, r in zip(prev_at, at, neutral, f["rest"])]
    f["tz_shift"] = [0 if pd.isna(p) else ARENAS[p][2] - ARENAS[c][2] for p, c in zip(prev_at, at)]
    f["body_clock"] = [ARENAS[tm][2] for tm in t["team"]]
    away_run = t.groupby("team_id", group_keys=False)["is_home"].apply(lambda s: _streak(1 - s))
    f["road_trip"] = away_run.clip(lower=0)

    # --- coaches
    co = pd.read_csv(COACHES_CSV, parse_dates=["start_date"]).sort_values("start_date")
    co["start_date"] = co["start_date"].astype(t["game_date"].dtype)
    who = pd.merge_asof(t[["game_date", "team"]].reset_index().sort_values("game_date"), co, left_on="game_date",
                        right_on="start_date", by="team").set_index("index").sort_index()
    t["coach"] = who["coach"].fillna("?")
    f["coach_pace"], f["coach_tot"] = _shrunk(t, "coach", "pace", 40), _shrunk(t, "coach", "tot", 40)
    f["coach_games"] = t.groupby(["team", "coach"]).cumcount().clip(upper=164)      # time to install his system
    f["coach_vs_line"] = _shrunk(t, "coach", "vs_line", 60)

    # --- players
    players = read_players()
    if upcoming is not None and len(upcoming):
        players = players[players["game_date"] < upcoming["game_date"].min()]
    values = player_values(players)
    lu, candidates = lineup_features(values, t[["team_id", "game_id", "season", "game_date", "is_upcoming"]], status,
                                     late_news)
    f = pd.concat([t[["team_id", "game_id"]], f], axis=1).merge(lu, on=["team_id", "game_id"], how="left")

    # --- one row per game
    f = f.copy()
    base = t[["game_id", "season", "season_type", "game_date", "is_upcoming"]].drop_duplicates("game_id")
    side = {}
    info = t[["team_id", "game_id", "team", "coach", "is_home"]].join(raw[["reg", "final", "h1"]])
    info["ot_periods"] = raw["ot_periods"]
    for s, h in [("h", 1), ("a", 0)]:
        i = info[info["is_home"] == h].drop(columns="is_home")
        x = i.merge(f, on=["team_id", "game_id"])
        side[s] = x.rename(columns={c: f"{s}_{c}" for c in x.columns if c != "game_id"})
    g = base.merge(side["h"], on="game_id").merge(side["a"].drop(columns="a_ot_periods"), on="game_id")
    g = g.rename(columns={"h_ot_periods": "ot_periods"})
    g["reg_total"], g["final_total"] = g["h_reg"] + g["a_reg"], g["h_final"] + g["a_final"]
    g["reg_margin"], g["final_margin"] = g["h_reg"] - g["a_reg"], g["h_final"] - g["a_final"]
    g["h_win"] = np.where(g["final_margin"].isna(), np.nan, (g["final_margin"] > 0).astype(float))

    # --- ratings, and the total they imply
    r = adjusted_ratings(raw)
    last = r[r["game_date"].isna()].drop(columns="game_date")
    r = r.dropna(subset=["game_date"])
    parts = []
    for part, tab, on in [(g[g["is_upcoming"] == 0], r, ["game_date", "team"]), (g[g["is_upcoming"] == 1], last, ["team"])]:
        for s in "ha":
            ren = {"team": f"{s}_team", "adj_off": f"{s}_adj_off", "adj_def": f"{s}_adj_def", "adj_pace": f"{s}_adj_pace"}
            keep = tab.rename(columns=ren)
            if s == "a":
                keep = keep.drop(columns=["lg_off", "lg_pace", "home_edge"])
            part = part.merge(keep, on=[ren.get(o, o) for o in on], how="left")
        parts.append(part)
    g = pd.concat(parts, ignore_index=True)
    g["exp_pace"] = g["lg_pace"] + g["h_adj_pace"] + g["a_adj_pace"]
    edge = np.where(sched.set_index("game_id")["neutral"].reindex(g["game_id"]).fillna(0) == 1, 0, g["home_edge"])
    g["h_exp"] = g["exp_pace"] * (g["lg_off"] + g["h_adj_off"] + g["a_adj_def"] + edge / 2) / 100
    g["a_exp"] = g["exp_pace"] * (g["lg_off"] + g["a_adj_off"] + g["h_adj_def"] - edge / 2) / 100
    g["exp_total"], g["exp_margin"] = g["h_exp"] + g["a_exp"], g["h_exp"] - g["a_exp"]
    g["exp_margin_abs"] = g["exp_margin"].abs()

    # --- league
    g["lg_reg"] = lg["reg"].reindex(g["game_date"]).to_numpy() * 2
    g["lg_reg_trend"] = lg14.reindex(g["game_date"]).to_numpy() * 2 - g["lg_reg"]
    g["lg_ftr"], g["lg_fg3a"] = (lg[c].reindex(g["game_date"]).to_numpy() for c in ["ftr", "fg3a_rate"])

    # --- calendar
    g = g.merge(sched[["game_id", "tip", "game_label", "neutral"]], on="game_id", how="left")
    g["neutral"] = g["neutral"].fillna(0)
    g["dow"], g["weekend"] = g["game_date"].dt.dayofweek, (g["game_date"].dt.dayofweek >= 5).astype(int)
    hour = g["tip"].dt.hour + g["tip"].dt.minute / 60
    g["tip_local"] = hour - g["h_team"].map(lambda x: ARENAS[x][2])
    g["matinee"] = (g["tip_local"] < 17).astype(int)
    g["month"] = g["game_date"].dt.month
    start = g.groupby("season")["game_date"].transform("min")
    g["season_day"] = (g["game_date"] - start).dt.days
    g["playoffs"] = (g["season_type"] == "Playoffs").astype(int)
    g["cup"] = g["game_label"].fillna("").str.contains("Cup").astype(int)
    g["altitude"] = g["h_team"].isin(["DEN", "UTA"]).astype(int)
    g["bubble"] = g["game_date"].between("2020-07-01", "2020-10-31").astype(int)
    g["no_crowd"] = g["game_date"].between("2020-07-01", "2021-05-16").astype(int)

    # --- head to head, and the playoff series so far (against what the ratings expected)
    g = g.sort_values(["game_date", "game_id"]).reset_index(drop=True)
    g["pair"] = [min(x, y) + max(x, y) for x, y in zip(g["h_team"], g["a_team"])]
    g["surprise"] = g["reg_total"] - g["exp_total"]
    # Is the whole league suddenly scoring more or less than the ratings expect (rule changes, whistle)?
    by_day = g.groupby("game_date")["surprise"].agg(["sum", "count"]).shift(1)
    for days, k in [(8, 15), (30, 40)]:      # pulled towards 0 as if k extra games had gone as expected
        r_ = by_day.rolling(days, min_periods=1).sum()
        g[f"lg_surprise{days}"] = (r_["sum"] / (r_["count"] + k)).reindex(g["game_date"]).to_numpy()
    prev = g.groupby("pair")["surprise"].shift(1)
    g["h2h_surprise"] = (prev.groupby(g["pair"]).rolling(6, min_periods=1).sum().reset_index(level=0, drop=True).sort_index()
                         / (prev.groupby(g["pair"]).rolling(6, min_periods=1).count().reset_index(level=0, drop=True).sort_index() + 3))
    g["h2h_surprise"] = g["h2h_surprise"].fillna(0)
    ser = g["season"] + g["pair"] + g["playoffs"].astype(str)
    g["meeting_no"] = g.groupby(ser).cumcount()
    s_sum = g["surprise"].fillna(0).groupby(ser).cumsum() - g["surprise"].fillna(0)
    g["series_surprise"] = np.where(g["playoffs"] == 1, s_sum / (g["meeting_no"] + 1.5), 0)

    # --- referees: how their earlier games went against expectation
    off = read_officials().merge(g[["game_id", "game_date", "surprise"]], on="game_id")
    fouls = t.groupby("game_id")[["pf", "ftr"]].sum().reset_index()
    off = off.merge(fouls, on="game_id").sort_values(["game_date", "game_id", "official"]).reset_index(drop=True)
    for c in ["surprise", "pf", "ftr"]:
        off.loc[off["game_id"].isin(g.loc[g["is_upcoming"] == 1, "game_id"]), c] = np.nan
        off[f"ref_{c}"] = _shrunk(off, "official", c, 60)
    refs = off.groupby("game_id")[["ref_surprise", "ref_pf", "ref_ftr"]].mean().reset_index()
    g = g.merge(refs, on="game_id", how="left")
    g["refs"] = g["game_id"].map(off.groupby("game_id")["official"].apply(", ".join))

    # --- matchup: my offence plus your defence, by type of point
    mu = {}
    for c in ["efg", "fg3a_rate", "fg3_pct", "fg2_pct", "ftr", "tov_pct", "oreb_pct", "paint", "fb", "second", "off"]:
        mu[f"mu_h_{c}"] = g[f"h_ew_{c}"] + g[f"a_ew_al_{c}"]
        mu[f"mu_a_{c}"] = g[f"a_ew_{c}"] + g[f"h_ew_al_{c}"]
        mu[f"mu_{c}"] = mu[f"mu_h_{c}"] + mu[f"mu_a_{c}"]
    # Sums of both teams: the total doesn't care who is at home, so give the models the simple version too.
    both = [c[2:] for c in g.columns if c.startswith("h_") and f"a_{c[2:]}" in g.columns
            and pd.api.types.is_numeric_dtype(g[c]) and c[2:] not in ("team_id", "reg", "final", "h1", "adj_off", "adj_def", "exp")]
    sums = pd.DataFrame({f"s_{c}": g[f"h_{c}"] + g[f"a_{c}"] for c in both})
    g = pd.concat([g, sums, pd.DataFrame(mu)], axis=1).merge(odds, on="game_id", how="left")
    # Bottom-up: tonight's available players at their usual rates, 240 minutes a side.
    g["players_total"] = (g["h_lu_pts"] + g["a_lu_pts"]) * 240 / 36
    return g.copy(), candidates


NOT_FEATURES = {"h_team_id", "a_team_id", "h_reg", "a_reg", "h_final", "a_final", "h_h1", "a_h1", "h_win", "h_team", "a_team",
                "h_coach", "a_coach"}
GAME_COLS = ["exp_pace", "h_exp", "a_exp", "exp_total", "exp_margin", "exp_margin_abs", "lg_off", "lg_pace", "home_edge",
             "lg_reg", "lg_reg_trend", "lg_surprise8", "lg_surprise30", "lg_ftr", "lg_fg3a", "neutral", "dow", "weekend", "tip_local", "matinee", "month",
             "season_day", "playoffs", "cup", "altitude", "no_crowd", "h2h_surprise", "meeting_no",
             "series_surprise", "ref_surprise", "ref_pf", "ref_ftr", "players_total"]
MARKET_COLS = ["line", "spread", "mkt_home_win", "line_open", "spread_open", "over_odds", "under_odds", "books"]
# These use bookmaker lines of EARLIER games. Left out of the independent model, so it owes the market nothing.
LINE_HISTORY = ("over", "vs_line")


def feature_cols(g: pd.DataFrame) -> list:
    """The independent model's inputs: no bookmaker information at all."""
    side = [c for c in g.columns if c.startswith(("h_", "a_", "s_", "mu_")) and c not in NOT_FEATURES
            and pd.api.types.is_numeric_dtype(g[c]) and not c.endswith(LINE_HISTORY) and "over_streak" not in c]
    return list(dict.fromkeys(GAME_COLS + side))


def group_of(c: str) -> str:
    x = c[2:] if c.startswith(("h_", "a_", "s_")) else c
    if c.startswith("ref_"):
        return "referees"
    if x.startswith("coach"):
        return "coaches"
    if x.startswith(("lu_", "lud_", "out_", "new_out", "star_")) or c == "players_total":
        return "players"
    if x.startswith("adj_") or c in ("exp_pace", "h_exp", "a_exp", "exp_total", "exp_margin", "exp_margin_abs", "home_edge"):
        return "ratings"
    if c.startswith("lg_"):
        return "league"
    if c.startswith("mu_"):
        return "matchup"
    if c in ("h2h_surprise", "meeting_no", "series_surprise"):
        return "history"
    if x in ("rest", "b2b", "in4", "in6", "travel_km", "tz_shift", "body_clock", "road_trip", "games") or c in GAME_COLS:
        return "schedule"
    return "form"
