"""Turns game logs into model features.

The one rule that matters: a game's features may only use games played BEFORE it. Every
rolling average is shifted by one game, so the model never sees the result it is predicting
(that mistake is called "leakage" and makes a model look far better in testing than it is).

Upcoming games go through exactly the same code: they are appended as rows with no stats,
so their features are the averages of everything played so far. One code path for training
and predicting means the model sees the same kind of numbers in both.

Player features come in eight groups (see FEATURE_GROUPS at the bottom):
    form          last 3, 5, 10, 20 games, season, last season, weighted (recent games count more)
    opponent      the opponent's defensive rating, points allowed, steals, blocks, pace
    team          his team's ratings, form, win rate, streak
    environment   home/away, rest, back-to-back, how lopsided the game looks
    head_to_head  how he has scored against this opponent before, relative to his usual
    availability  teammates out (and how many points they take with them), games he missed,
                  minutes trend (rotation changes)
    matchup       how this defence treats players of his position (guards, forwards, centers)
    suppression   how far below/above their usual players score against this defence, and his
                  own recent gap between expected and actual points
"""
import math

import numpy as np
import pandas as pd

# Team stats averaged before each game (for the team and, separately, for its opponent).
TEAM_STATS = [
    "pts", "fga", "fg2a", "fg3a", "fta", "oreb", "dreb", "reb", "ast", "tov", "stl", "blk",
    "off_rating", "def_rating", "net_rating", "pace", "efg_pct", "ts_pct", "oreb_pct",
    "tm_tov_pct", "pts_2nd_chance", "pts_paint", "pts_fb", "pts_off_tov", "pct_fga_3pt", "win",
]
# What a team lets its opponents do: its defensive profile.
AGAINST_STATS = ["pts", "fga", "fg3a", "fta", "oreb", "efg_pct", "tov", "pts_2nd_chance", "pts_paint", "pts_fb"]

# What the team model predicts, for each team in a game.
TEAM_TARGETS = ["pts", "fga", "fg2a", "fg3a", "fta", "oreb", "reb", "pace",
                "pts_2nd_chance", "pts_paint", "pts_fb", "tov"]

PLAYER_STATS = ["pts", "minutes", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "reb", "ast", "tov", "stl", "blk",
                "usg_pct", "ts_pct", "pct_pts", "pct_fga", "plus_minus", "pie"]
L3_STATS = ["pts", "minutes", "fga", "fta", "usg_pct"]
L20_STATS = ["pts", "minutes", "fga", "fg3a", "fta", "usg_pct", "ts_pct", "pct_pts"]
EWM_STATS = ["pts", "minutes", "fga", "fta", "usg_pct"]
EWM_HALFLIFE = 5   # games: a game 5 games ago counts half as much as the latest one
PLAYER_TARGETS = ["pts", "minutes", "fga", "reb", "ast"]
# The slice of the team matchup features each player row also gets.
PLAYER_TEAM_CONTEXT = [
    "is_home", "is_playoffs", "t_rest_days", "t_b2b", "o_rest_days", "o_b2b",
    "t_l10_pts", "t_l10_off_rating", "t_l10_pace", "t_szn_pace", "t_l10_win", "t_szn_win", "t_streak",
    "t_l10_net_rating", "t_szn_net_rating",
    "o_l10_def_rating", "o_szn_def_rating", "o_l10_net_rating", "o_szn_net_rating",
    "o_l10_against_pts", "o_szn_against_pts", "o_l10_against_efg_pct", "o_l10_against_fg3a",
    "o_l10_against_fta", "o_l10_against_pts_paint", "o_l10_stl", "o_l10_blk", "o_szn_stl", "o_szn_blk",
    "o_l10_pace", "o_szn_pace", "o_l10_win", "o_streak", "d_net", "d_szn_net",
]
# Text columns CatBoost can use directly (the other models only see numbers).
CAT_COLS = ["player_key", "team", "opp", "pos_group"]

# A player under-performs when he scores less than this share of his usual (season average).
UNDER_SHARE = 0.8
# ...and only players who usually score at least this many are judged.
UNDER_MIN_BASELINE = 5.0
# Missed this many of his team's games in a row: treated as out for the next one.
OUT_AFTER_MISSED = 2
# A teammate whose absence matters: 5+ games and 15+ minutes a game this season...
REGULAR_GAMES, REGULAR_MINUTES = 5, 15
# ...who has missed at most this many games in a row so far. After that the team has adapted and
# its form numbers already show it; and a season-ending absence can't be told apart from a long one.
OUT_MAX_MISSED = 15


def _rolling(df: pd.DataFrame, key: str, cols: list, window: int, prefix: str) -> pd.DataFrame:
    """Mean of the previous `window` games per `key`, excluding the current game."""
    prev = df.groupby(key)[cols].shift(1)
    out = prev.groupby(df[key]).rolling(window, min_periods=min(3, window)).mean()
    out = out.reset_index(level=0, drop=True).sort_index()
    return out.add_prefix(prefix)


def _ewm(df: pd.DataFrame, key: str, cols: list, prefix: str) -> pd.DataFrame:
    """Weighted average of all previous games, recent ones counting most."""
    prev = df.groupby(key)[cols].shift(1)
    out = prev.groupby(df[key]).ewm(halflife=EWM_HALFLIFE, min_periods=3, ignore_na=True).mean()
    out = out.reset_index(level=0, drop=True).sort_index()
    return out.add_prefix(prefix)


def _season_to_date(df: pd.DataFrame, keys: list, cols: list, prefix: str) -> pd.DataFrame:
    """Mean of all previous games per `keys` (e.g. player + season), excluding the current game.

    Running sum / running count of the games before this one. Missing values (upcoming
    games, stats the NBA didn't record) count as neither."""
    values = df[cols]
    groups = [df[k] for k in keys]
    sums = values.fillna(0).groupby(groups).cumsum() - values.fillna(0)
    counts = values.notna().astype(int).groupby(groups).cumsum() - values.notna().astype(int)
    return (sums / counts.where(counts > 0)).add_prefix(prefix)


def _streak(wins: pd.Series) -> np.ndarray:
    """Win (+) or losing (-) streak going into each game. NaN results (upcoming games) keep it."""
    out, current = np.zeros(len(wins)), 0
    for i, w in enumerate(wins.to_numpy()):
        out[i] = current
        if w == 1:
            current = current + 1 if current > 0 else 1
        elif w == 0:
            current = current - 1 if current < 0 else -1
    return out


def next_season(season: str) -> str:
    start = int(season[:4]) + 1
    return f"{start}-{str(start + 1)[-2:]}"


def _with_upcoming_team_rows(games: pd.DataFrame, upcoming: pd.DataFrame) -> pd.DataFrame:
    """Append one stat-less row per team for each upcoming game."""
    if upcoming is None or upcoming.empty:
        return games.assign(is_upcoming=0)
    rows = []
    for g in upcoming.itertuples():
        season_type = "Playoffs" if g.game_id.startswith("004") else "Regular Season"
        for team_id, team, opp, home in [(g.home_team_id, g.home, g.away, 1), (g.away_team_id, g.away, g.home, 0)]:
            rows.append(dict(team_id=team_id, game_id=g.game_id, season=g.season, season_type=season_type,
                             game_date=g.game_date, team=team, opp=opp, is_home=home))
    future = pd.DataFrame(rows)
    future = future[~future["game_id"].isin(games["game_id"])]
    return pd.concat([games.assign(is_upcoming=0), future.assign(is_upcoming=1)], ignore_index=True)


def build_team_features(games: pd.DataFrame, upcoming: pd.DataFrame | None = None) -> tuple[pd.DataFrame, list]:
    """One row per team per game (played and upcoming) with the team's and its opponent's
    form going into the game. Returns the frame and the list of feature columns."""
    df = _with_upcoming_team_rows(games, upcoming)

    # The opponent's stats in the same game are what this team "allowed".
    against = df[["game_id", "team_id"] + AGAINST_STATS].rename(
        columns={"team_id": "opp_team_id", **{c: f"against_{c}" for c in AGAINST_STATS}})
    pairs = df[["game_id", "team_id"]].merge(against, on="game_id")
    pairs = pairs[pairs["team_id"] != pairs["opp_team_id"]]
    df = df.merge(pairs, on=["game_id", "team_id"], how="left")

    df = df.sort_values(["game_date", "game_id", "team_id"]).reset_index(drop=True)
    stat_cols = TEAM_STATS + [f"against_{c}" for c in AGAINST_STATS]
    feats = pd.concat([
        _rolling(df, "team_id", stat_cols, 10, "l10_"),
        _rolling(df, "team_id", ["pts", "net_rating", "win", "against_pts"], 3, "l3_"),
        _season_to_date(df, ["team_id", "season"], stat_cols, "szn_"),
    ], axis=1)
    feats["streak"] = df.groupby("team_id", group_keys=False)["win"].apply(
        lambda s: pd.Series(_streak(s), index=s.index))
    prev_date = df.groupby("team_id")["game_date"].shift(1)
    feats["rest_days"] = (df["game_date"] - prev_date).dt.days.clip(upper=7)
    feats["b2b"] = (feats["rest_days"] == 1).astype(int)
    feats["games_this_season"] = df.groupby(["team_id", "season"]).cumcount()

    # Put the team's features and its opponent's side by side.
    own = pd.concat([df[["game_id", "team_id", "opp_team_id"]], feats.add_prefix("t_")], axis=1)
    opp = pd.concat([df[["game_id", "team_id"]], feats.add_prefix("o_")], axis=1).rename(
        columns={"team_id": "opp_team_id"})
    matchup = own.merge(opp, on=["game_id", "opp_team_id"], how="left")

    base_cols = ["team_id", "game_id", "season", "season_type", "game_date", "team", "opp",
                 "is_home", "is_upcoming"] + TEAM_TARGETS + ["win"]
    out = df[list(dict.fromkeys(base_cols))].merge(matchup, on=["game_id", "team_id"], how="left")
    out["is_playoffs"] = (out["season_type"] == "Playoffs").astype(int)
    # Differences make the matchup explicit: "my offence against your defence".
    out["d_off_vs_def"] = out["t_l10_off_rating"] - out["o_l10_def_rating"]
    out["d_net"] = out["t_l10_net_rating"] - out["o_l10_net_rating"]
    out["d_szn_net"] = out["t_szn_net_rating"] - out["o_szn_net_rating"]
    out["d_rest"] = out["t_rest_days"] - out["o_rest_days"]

    feature_cols = (["is_home", "is_playoffs", "d_off_vs_def", "d_net", "d_szn_net", "d_rest"]
                    + [c for c in out.columns if c.startswith(("t_", "o_"))])
    return out, feature_cols


def _with_upcoming_player_rows(players: pd.DataFrame, roster: pd.DataFrame, team_rows: pd.DataFrame) -> pd.DataFrame:
    """Append a stat-less row for every active player on each team with an upcoming game."""
    upcoming = team_rows.loc[team_rows["is_upcoming"] == 1,
                             ["game_id", "season", "season_type", "game_date", "team_id", "team", "opp", "is_home"]]
    if upcoming.empty or roster is None:
        return players.assign(is_upcoming=0)
    future = upcoming.merge(roster[["player_id", "player", "position", "team_id"]], on="team_id")
    return pd.concat([players.assign(is_upcoming=0), future.assign(is_upcoming=1)], ignore_index=True)


def _team_games_missed(df: pd.DataFrame, team_feats: pd.DataFrame, last_played: pd.Series) -> np.ndarray:
    """How many of his current team's games he missed since his last game."""
    team_dates = (team_feats.loc[team_feats["is_upcoming"] == 0].groupby("team_id")["game_date"]
                  .apply(lambda s: np.sort(s.unique())).to_dict())
    missed = np.full(len(df), np.nan)
    for i, (team_id, last, now) in enumerate(zip(df["team_id"], last_played, df["game_date"])):
        dates = team_dates.get(team_id)
        if dates is not None and not pd.isna(last):
            missed[i] = (np.searchsorted(dates, now.to_datetime64())
                         - np.searchsorted(dates, last.to_datetime64(), "right"))
    return missed


def _absences(df: pd.DataFrame, team_feats: pd.DataFrame, extra_out: set) -> pd.DataFrame:
    """For each team in each game: its regulars who did not play, and the points, shots and
    minutes they usually account for. When a scorer sits, his shots go to his teammates.

    Past games: a regular is "out" when his team played between two of his games for that
    team (same season) and he didn't appear. Upcoming games: anyone who missed his team's last
    OUT_AFTER_MISSED games, plus anyone named in `extra_out` (the app's "who's out" box).
    His usual numbers are his season averages going into the game, so nothing leaks."""
    stats = ["p_szn_pts", "p_szn_fga", "p_szn_minutes", "p_games_this_season"]
    played = df.loc[df["is_upcoming"] == 0, ["player_id", "game_id", "season", "team_id", "game_date"] + stats]
    played = played.sort_values(["player_id", "game_date"])
    new_stint = ((played["team_id"] != played.groupby("player_id")["team_id"].shift())
                 | (played["season"] != played.groupby("player_id")["season"].shift()))
    played["stint"] = new_stint.cumsum()
    stints = played.groupby("stint").agg(player_id=("player_id", "first"), team_id=("team_id", "first"),
                                         season=("season", "first"), first=("game_date", "min"),
                                         last=("game_date", "max")).reset_index(drop=True)
    tg = team_feats.loc[team_feats["is_upcoming"] == 0, ["team_id", "game_id", "season", "game_date"]]
    tg = tg.sort_values(["team_id", "game_date"])
    tg["prev_game_id"] = tg.groupby("team_id")["game_id"].shift()
    tg["team_game_no"] = tg.groupby("team_id").cumcount()
    cand = stints.merge(tg, on=["team_id", "season"])
    cand = cand[(cand["game_date"] > cand["first"]) & (cand["game_date"] < cand["last"])]
    keys = played[["player_id", "game_id"]].assign(played=1)
    cand = cand.merge(keys, on=["player_id", "game_id"], how="left")
    cand = cand[cand["played"].isna()].drop(columns="played")
    # How many games in a row he had already missed before this one (same rule as upcoming games).
    last = played[["player_id", "team_id", "game_date"]].rename(columns={"game_date": "last_date"})
    cand = pd.merge_asof(cand.sort_values("game_date"), last.sort_values("last_date"), left_on="game_date",
                         right_on="last_date", by=["player_id", "team_id"], direction="backward")
    numbers = tg[["team_id", "game_date", "team_game_no"]]
    cand = cand.merge(numbers.rename(columns={"game_date": "last_date", "team_game_no": "last_no"}),
                      on=["team_id", "last_date"], how="left")
    cand = cand[(cand["team_game_no"] - cand["last_no"] - 1) <= OUT_MAX_MISSED]
    # Did he play his team's previous game? Then this absence is news the form numbers can't know yet.
    cand = cand.merge(keys.rename(columns={"game_id": "prev_game_id", "played": "new"}),
                      on=["player_id", "prev_game_id"], how="left")
    # His season averages as of that date = the ones going into his next game.
    cand = pd.merge_asof(cand.sort_values("game_date"), played[["player_id", "game_date"] + stats]
                         .sort_values("game_date").rename(columns={"game_date": "next_date"}),
                         left_on="game_date", right_on="next_date", by="player_id", direction="forward",
                         allow_exact_matches=False)
    past = cand[["team_id", "game_id", "new"] + stats]

    up = df.loc[df["is_upcoming"] == 1]
    missed = up["p_team_games_missed"]
    out_now = up[((missed >= OUT_AFTER_MISSED) & (missed <= OUT_MAX_MISSED)) | up["player_id"].isin(extra_out)]
    future = out_now[["team_id", "game_id"] + stats].assign(
        new=np.where(out_now["p_team_games_missed"].fillna(0) < 1, 1.0, np.nan))

    a = pd.concat([past, future], ignore_index=True)
    a = a[(a["p_games_this_season"] >= REGULAR_GAMES) & (a["p_szn_minutes"] >= REGULAR_MINUTES)]
    a["new_pts"] = a["p_szn_pts"].where(a["new"] == 1, 0)
    return a.groupby(["team_id", "game_id"]).agg(
        out_n=("p_szn_pts", "size"), out_pts=("p_szn_pts", "sum"), out_fga=("p_szn_fga", "sum"),
        out_min=("p_szn_minutes", "sum"), out_top_pts=("p_szn_pts", "max"), out_new_pts=("new_pts", "sum"),
    ).reset_index()


def _defence_by_position(df: pd.DataFrame, team_feats: pd.DataFrame) -> pd.DataFrame:
    """How each defence has treated opposing scorers going into each game, overall and by
    position: their points as a share of their usual (ratio) and points above/below usual
    per player (diff). Works per scorer relative to his own average, so it doesn't depend
    on how many players the database holds for older seasons."""
    ok = ((df["is_upcoming"] == 0) & (df["minutes"] > 0) & (df["baseline_pts"] >= UNDER_MIN_BASELINE)
          & (df["p_games_this_season"] >= 3))
    scorers = df.loc[ok, ["game_id", "opp_team_id", "pos_group", "pts", "baseline_pts"]]
    grid = team_feats[["team_id", "game_id", "season", "game_date"]].sort_values(["game_date", "game_id", "team_id"])
    frames = []
    for pos in ["G", "F", "C", "all"]:
        s = scorers if pos == "all" else scorers[scorers["pos_group"] == pos]
        agg = s.groupby(["game_id", "opp_team_id"]).agg(pts=("pts", "sum"), base=("baseline_pts", "sum"),
                                                        n=("pts", "size")).reset_index()
        g = grid.merge(agg.rename(columns={"opp_team_id": "team_id"}), on=["game_id", "team_id"], how="left")
        g[["pts", "base", "n"]] = g[["pts", "base", "n"]].fillna(0)
        prev = g.groupby("team_id")[["pts", "base", "n"]].shift(1).fillna(0)
        l10 = prev.groupby(g["team_id"]).rolling(10, min_periods=3).sum().reset_index(level=0, drop=True).sort_index()
        szn = g[["pts", "base", "n"]].groupby([g["team_id"], g["season"]]).cumsum() - g[["pts", "base", "n"]]
        out = g[["team_id", "game_id"]].copy()
        out["l10_ratio"] = l10["pts"] / l10["base"].where(l10["base"] > 0)
        out["l10_diff"] = (l10["pts"] - l10["base"]) / l10["n"].where(l10["n"] > 0)
        out["szn_ratio"] = szn["pts"] / szn["base"].where(szn["base"] > 20)
        out["szn_diff"] = (szn["pts"] - szn["base"]) / szn["n"].where(szn["n"] > 0)
        frames.append(out.assign(pos_group=pos))
    return pd.concat(frames, ignore_index=True).rename(columns={"team_id": "opp_team_id"})


def build_player_features(players: pd.DataFrame, team_feats: pd.DataFrame, roster: pd.DataFrame | None = None,
                          extra_out: set | None = None) -> tuple[pd.DataFrame, list]:
    """One row per player per game (played and upcoming) with everything in the module
    docstring. Returns the frame and the numeric feature columns (CAT_COLS are extra).

    Each upcoming date is built on its own, so a game 2 days out sees exactly what tonight's
    game sees (real games only), never a stat-less row for tomorrow's game in its averages."""
    dates = sorted(team_feats.loc[team_feats["is_upcoming"] == 1, "game_date"].unique())
    if len(dates) > 1 and roster is not None:
        parts = [_build_player_features(players, team_feats[(team_feats["is_upcoming"] == 0)
                                                            | (team_feats["game_date"] == d)], roster, extra_out)
                 for d in dates]
        cols = parts[0][1]
        df = pd.concat([parts[0][0]] + [p[p["is_upcoming"] == 1] for p, _ in parts[1:]], ignore_index=True)
        return df.sort_values(["game_date", "game_id", "player_id"]).reset_index(drop=True), cols
    return _build_player_features(players, team_feats, roster, extra_out)


def _build_player_features(players: pd.DataFrame, team_feats: pd.DataFrame, roster: pd.DataFrame | None,
                           extra_out: set | None) -> tuple[pd.DataFrame, list]:
    df = _with_upcoming_player_rows(players, roster, team_feats)
    df = df.sort_values(["game_date", "game_id", "player_id"]).reset_index(drop=True)

    # --- form
    feats = pd.concat([
        _rolling(df, "player_id", L3_STATS, 3, "p_l3_"),
        _rolling(df, "player_id", PLAYER_STATS, 5, "p_l5_"),
        _rolling(df, "player_id", PLAYER_STATS, 10, "p_l10_"),
        _rolling(df, "player_id", L20_STATS, 20, "p_l20_"),
        _season_to_date(df, ["player_id", "season"], PLAYER_STATS, "p_szn_"),
        _ewm(df, "player_id", EWM_STATS, "p_ewm_"),
    ], axis=1)
    for w in ["l10", "szn"]:   # shooting % from made / attempted, as the NBA does
        feats[f"p_{w}_fg_pct"] = feats[f"p_{w}_fgm"] / feats[f"p_{w}_fga"].where(feats[f"p_{w}_fga"] > 0)
        feats[f"p_{w}_fg3_pct"] = feats[f"p_{w}_fg3m"] / feats[f"p_{w}_fg3a"].where(feats[f"p_{w}_fg3a"] > 0)
        feats[f"p_{w}_ft_pct"] = feats[f"p_{w}_ftm"] / feats[f"p_{w}_fta"].where(feats[f"p_{w}_fta"] > 0)
    prev = df.groupby("player_id")[["pts", "minutes"]].shift(1)
    for col, w in [("pts", 10), ("minutes", 10), ("pts", 20)]:
        feats[f"p_l{w}_std_{col}"] = (prev[col].groupby(df["player_id"]).rolling(w, min_periods=3).std()
                                      .reset_index(level=0, drop=True).sort_index())
    feats["p_last_pts"] = prev["pts"]
    feats["p_last_minutes"] = prev["minutes"]
    for col in ["pts", "minutes", "fga", "usg_pct"]:
        feats[f"p_trend_{col}"] = feats[f"p_l5_{col}"] - feats[f"p_szn_{col}"]
    feats["p_trend_ewm_pts"] = feats["p_ewm_pts"] - feats["p_szn_pts"]
    feats["p_rotation_change"] = feats["p_l3_minutes"] - feats["p_l20_minutes"]
    played = df["pts"].notna().astype(int)
    feats["p_games_this_season"] = played.groupby([df["player_id"], df["season"]]).cumsum() - played

    # Last season's averages: what he is "supposed" to score before this season says much.
    last = (df[df["is_upcoming"] == 0].groupby(["player_id", "season"])[["pts", "minutes", "usg_pct"]].mean()
            .reset_index())
    last["season"] = last["season"].map(next_season)
    last = last.rename(columns={"pts": "p_prev_szn_pts", "minutes": "p_prev_szn_minutes",
                                "usg_pct": "p_prev_szn_usg_pct"})
    feats = pd.concat([feats, df[["player_id", "season"]].merge(last, on=["player_id", "season"], how="left")
                       .drop(columns=["player_id", "season"]).set_index(df.index)], axis=1)

    # --- availability: days since his last game, and his team's games he missed in between
    # (a sign of an injury, or of falling out of the rotation).
    played_date = df["game_date"].where(df["is_upcoming"] == 0)
    last_played = played_date.groupby(df["player_id"]).shift(1).groupby(df["player_id"]).ffill()
    feats["p_days_rest"] = (df["game_date"] - last_played).dt.days.clip(upper=30)
    feats["p_team_games_missed"] = _team_games_missed(df, team_feats, last_played)

    pos = df["position"].fillna("").str.split("-").str[0]
    df["pos_group"] = pos.map({"Guard": "G", "Forward": "F", "Center": "C"}).fillna("F")
    feats["is_guard"] = (df["pos_group"] == "G").astype(int)
    feats["is_center"] = (df["pos_group"] == "C").astype(int)

    df = pd.concat([df, feats], axis=1)
    context = team_feats[["game_id", "team_id", "opp_team_id"] + PLAYER_TEAM_CONTEXT].drop(columns="is_home")
    df = df.merge(context, on=["game_id", "team_id"], how="left")
    df["abs_d_net"] = df["d_net"].abs()   # lopsided games: starters may sit the 4th quarter

    # His usual scoring: season average once he has 3 games this season, else his last 10.
    df["baseline_pts"] = df["p_szn_pts"].where(df["p_games_this_season"] >= 3, df["p_l10_pts"])
    df["under"] = np.where(df["pts"].isna(), np.nan, (df["pts"] < UNDER_SHARE * df["baseline_pts"]).astype(float))

    # --- suppression: his own recent gap between actual and usual points
    df["resid"] = df["pts"] - df["baseline_pts"]
    df = df.sort_values(["game_date", "game_id", "player_id"]).reset_index(drop=True)
    df["p_l10_resid"] = _rolling(df, "player_id", ["resid"], 10, "")["resid"]

    # --- head to head: his games against this opponent (all seasons), relative to his usual
    h2h = _season_to_date(df, ["player_id", "opp"], ["pts", "resid", "minutes"], "p_h2h_")
    has_pts = df["pts"].notna().astype(int)
    h2h["p_h2h_games"] = has_pts.groupby([df["player_id"], df["opp"]]).cumsum() - has_pts
    df = pd.concat([df, h2h], axis=1)

    # --- matchup + suppression by this defence
    d = _defence_by_position(df, team_feats)
    by_pos = d[d["pos_group"] != "all"].rename(columns={c: f"o_pos_{c}" for c in ["l10_ratio", "l10_diff",
                                                                                     "szn_ratio", "szn_diff"]})
    overall = d[d["pos_group"] == "all"].drop(columns="pos_group").rename(
        columns={c: f"o_supp_{c}" for c in ["l10_ratio", "l10_diff", "szn_ratio", "szn_diff"]})
    df = df.merge(by_pos, on=["game_id", "opp_team_id", "pos_group"], how="left")
    df = df.merge(overall, on=["game_id", "opp_team_id"], how="left")

    # --- teammates (and opponents) out
    a = _absences(df, team_feats, set(extra_out or ()))
    df = df.merge(a.add_prefix("t_").rename(columns={"t_team_id": "team_id", "t_game_id": "game_id"}),
                  on=["team_id", "game_id"], how="left")
    df = df.merge(a[["team_id", "game_id", "out_n", "out_pts"]].rename(
        columns={"team_id": "opp_team_id", "out_n": "o_out_n", "out_pts": "o_out_pts"}),
        on=["opp_team_id", "game_id"], how="left")
    df = df.copy()   # many columns were added one by one; defragment
    out_cols = [c for c in df.columns if c.startswith(("t_out_", "o_out_"))]
    df[out_cols] = df[out_cols].fillna(0)
    df["p_share_of_out"] = df["t_out_pts"] / (df["t_out_pts"] + df["p_szn_pts"]).where(lambda x: x > 0)

    df["player_key"] = df["player_id"].astype(str)
    df = df.sort_values(["game_date", "game_id", "player_id"]).reset_index(drop=True)
    feature_cols = ([c for c in df.columns if c.startswith("p_")] + PLAYER_TEAM_CONTEXT
                    + ["abs_d_net", "is_guard", "is_center"]
                    + [c for c in df.columns if c.startswith(("o_pos_", "o_supp_", "t_out_", "o_out_"))])
    return df, list(dict.fromkeys(feature_cols))


def feature_group(col: str) -> str:
    """Which of the eight groups a player feature belongs to (for the app and SQL)."""
    if col.startswith("p_h2h_"):
        return "head_to_head"
    if col.startswith("o_pos_"):
        return "matchup"
    if col.startswith("o_supp_") or col == "p_l10_resid":
        return "suppression"
    if col.startswith(("t_out_", "o_out_")) or col in ("p_team_games_missed", "p_days_rest", "p_rotation_change",
                                                         "p_share_of_out"):
        return "availability"
    if col in ("is_home", "is_playoffs", "t_rest_days", "t_b2b", "o_rest_days", "o_b2b", "d_net", "d_szn_net",
               "abs_d_net"):
        return "environment"
    if col.startswith("o_"):
        return "opponent"
    if col.startswith("t_"):
        return "team"
    return "form"


def line_index(line: float) -> int:
    """Column of the points grid for 'scores under `line`': points are whole numbers, so under
    18.5 and under 19 are both 'scores 18 or fewer', the grid column for 18.5."""
    return max(0, math.ceil(line) - 1)
