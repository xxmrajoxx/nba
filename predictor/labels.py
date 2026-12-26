"""Plain-English names for feature columns, so the app can say why a player was flagged."""

STAT_NAMES = {
    "pts": "points", "fga": "shot attempts", "fg2a": "2-point attempts", "fg3a": "3-point attempts",
    "fta": "free-throw attempts", "oreb": "offensive rebounds", "dreb": "defensive rebounds",
    "reb": "rebounds", "ast": "assists", "tov": "turnovers", "minutes": "minutes",
    "off_rating": "offensive rating", "def_rating": "defensive rating", "net_rating": "net rating",
    "pace": "pace", "efg_pct": "effective FG%", "ts_pct": "true shooting %", "oreb_pct": "offensive rebound %",
    "tm_tov_pct": "turnover %", "pts_2nd_chance": "second-chance points", "pts_paint": "paint points",
    "pts_fb": "fast-break points", "pts_off_tov": "points off turnovers", "pct_fga_3pt": "share of shots from 3",
    "win": "win rate", "usg_pct": "usage rate", "pct_pts": "share of team points", "pct_fga": "share of team shots",
    "plus_minus": "plus/minus", "pie": "player impact estimate", "fgm": "field goals made", "fg3m": "3-pointers made",
    "ftm": "free throws made", "stl": "steals", "blk": "blocks", "fg_pct": "FG%", "fg3_pct": "3P%", "ft_pct": "FT%",
    "resid": "points vs his usual",
}
WINDOWS = {"l3": "last 3", "l5": "last 5", "l10": "last 10", "l20": "last 20", "szn": "season",
           "ewm": "weighted recent", "h2h": "vs this opponent", "prev": "last season"}
SIDES = {"p": "his", "t": "team", "o": "opponent"}
SPECIAL = {
    "t_streak": "team win/loss streak", "o_streak": "opponent win/loss streak",
    "t_rest_days": "team days of rest", "o_rest_days": "opponent days of rest", "t_b2b": "team on a back-to-back",
    "o_b2b": "opponent on a back-to-back", "is_home": "playing at home", "is_playoffs": "playoff game",
    "p_days_rest": "days since his last game", "p_team_games_missed": "team games he missed in a row",
    "p_last_pts": "points in his last game", "p_last_minutes": "minutes in his last game",
    "p_games_this_season": "games played this season", "d_off_vs_def": "team offence minus opponent defence",
    "d_net": "net rating gap (last 10)", "d_szn_net": "net rating gap (season)", "d_rest": "rest advantage",
    "is_guard": "is a guard", "is_center": "is a center",
    "p_prev_szn_pts": "his points (last season)", "p_prev_szn_minutes": "his minutes (last season)",
    "p_prev_szn_usg_pct": "his usage rate (last season)", "p_h2h_games": "games vs this opponent",
    "p_l10_resid": "his points vs usual (last 10)", "p_trend_ewm_pts": "his weighted scoring trend",
    "p_rotation_change": "his minutes, last 3 vs last 20", "p_share_of_out": "his share of the missing scoring",
    "abs_d_net": "how lopsided the matchup is", "o_b2b": "opponent on a back-to-back",
    "o_pos_l10_ratio": "opponent vs his position: share of usual (last 10)",
    "o_pos_szn_ratio": "opponent vs his position: share of usual (season)",
    "o_pos_l10_diff": "opponent vs his position: points vs usual (last 10)",
    "o_pos_szn_diff": "opponent vs his position: points vs usual (season)",
    "o_supp_l10_ratio": "opponent holds scorers to (share of usual, last 10)",
    "o_supp_szn_ratio": "opponent holds scorers to (share of usual, season)",
    "o_supp_l10_diff": "opponent: scorers' points vs usual (last 10)",
    "o_supp_szn_diff": "opponent: scorers' points vs usual (season)",
    "t_out_n": "teammates out", "t_out_pts": "teammates out: their points a game",
    "t_out_fga": "teammates out: their shots a game", "t_out_min": "teammates out: their minutes",
    "t_out_top_pts": "best scorer out: his points a game", "t_out_new_pts": "teammates newly out: points a game",
    "o_out_n": "opponents out", "o_out_pts": "opponents out: their points a game",
}
PCT_STATS = {"efg_pct", "ts_pct", "oreb_pct", "tm_tov_pct", "pct_fga_3pt", "win", "usg_pct", "pct_pts", "pct_fga",
             "fg_pct", "fg3_pct", "ft_pct", "ratio"}


def feature_label(col: str) -> str:
    if col in SPECIAL:
        return SPECIAL[col]
    parts = col.split("_")
    side = SIDES.get(parts[0], "")
    rest = parts[1:]
    if rest and rest[0] == "trend":
        return f"{side} {STAT_NAMES.get('_'.join(rest[1:]), '_'.join(rest[1:]))} trend (last 5 vs season)"
    if rest and rest[0] == "prev" and len(rest) > 2:
        return f"{side} {STAT_NAMES.get('_'.join(rest[2:]), '_'.join(rest[2:]))} (last season)"
    if rest and rest[0] in WINDOWS and len(rest) > 1 and rest[1] == "std":
        return f"{side} {STAT_NAMES.get('_'.join(rest[2:]), '')} swings ({WINDOWS[rest[0]]})"
    window = WINDOWS.get(rest[0], "") if rest else ""
    stat = rest[1:] if window else rest
    allowed = bool(stat) and stat[0] == "against"
    if allowed:
        stat = stat[1:]
    name = STAT_NAMES.get("_".join(stat), "_".join(stat))
    if allowed:
        return f"{side} {name} allowed ({window})".strip()
    return f"{side} {name} ({window})".strip()


def format_value(col: str, value) -> str:
    if value is None or value != value:
        return "n/a"
    stat = col.split("_", 2)[-1]
    if stat in PCT_STATS or col.endswith(tuple(PCT_STATS)):
        return f"{value * 100:.0f}%" if abs(value) <= 1.5 else f"{value:.1f}"
    return f"{value:.1f}" if abs(value) < 100 else f"{value:.0f}"
