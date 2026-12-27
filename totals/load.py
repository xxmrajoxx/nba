"""Loads what the nba database doesn't have, into schema `tot`:

    scores     quarter scores (ESPN)      -> regulation points, overtime removed
    odds       bookmaker lines (ESPN)     -> what the model has to beat
    officials  referees (ESPN)
    players    every player's box score (stats.nba.com)

Each step only fetches what is missing, so the first run is long and daily runs take seconds.
ESPN's feeds are public but undocumented: requests are spaced out, and a missing field is never fatal.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

import db

logger = logging.getLogger(__name__)

SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"
# ESPN's team codes where they differ from the NBA's.
TEAM_CODES = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX",
              "BK": "BKN", "CHO": "CHA"}
WORKERS, REQUESTS_PER_SECOND = 4, 6

_session = threading.local()
_lock, _next = threading.Lock(), [0.0]


def get_json(url: str, params: dict | None = None, tries: int = 4) -> dict | None:
    """GET with a shared speed limit and retries. None if ESPN has nothing there (404)."""
    if not hasattr(_session, "s"):
        _session.s = requests.Session()
    for attempt in range(tries):
        with _lock:
            wait = _next[0] - time.monotonic()
            _next[0] = max(time.monotonic(), _next[0]) + 1 / REQUESTS_PER_SECOND
        if wait > 0:
            time.sleep(wait)
        try:
            r = _session.s.get(url, params=params, timeout=30)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()
        except (requests.RequestException, ValueError) as e:
            if attempt == tries - 1:
                raise
            logger.warning(f"{url}: {e}; retrying")
            time.sleep(5 * 2 ** attempt)


def nba_code(espn_code: str) -> str:
    return TEAM_CODES.get(espn_code, espn_code)


def _all_games() -> pd.DataFrame:
    """Every regular-season and playoff game in the schedule."""
    g = db.read_sql("""
        SELECT s.game_id, s.season, s.game_date, s.home_team_tricode AS home, s.away_team_tricode AS away
        FROM dbo.schedule AS s
        WHERE s.game_id LIKE '00[2456]%' AND s.home_team_id IN (SELECT team_id FROM dbo.team)
    """)
    g["game_date"] = pd.to_datetime(g["game_date"])
    return g


# ------------------------------------------------------------------ quarter scores
def _parse_event(e: dict) -> dict | None:
    c = e["competitions"][0]
    side = {t["homeAway"]: t for t in c["competitors"]}
    if "home" not in side or "away" not in side:
        return None
    row = {"espn_id": e["id"], "neutral_site": bool(c.get("neutralSite", False)),
           "espn_date": pd.Timestamp(e["date"]).tz_convert("America/New_York").tz_localize(None).normalize(),
           "final": e["status"]["type"].get("completed", False)}
    for s in ("home", "away"):
        q = [int(float(x["value"])) for x in side[s].get("linescores", []) if x.get("value") is not None]
        row[s] = nba_code(side[s]["team"]["abbreviation"])
        done = row["final"] and len(q) >= 4
        row[f"{s}_reg_pts"] = sum(q[:4]) if done else None
        row[f"{s}_h1_pts"] = sum(q[:2]) if done else None
        row[f"{s}_pts"] = int(side[s].get("score") or 0) if row["final"] else None
        row["ot_periods"] = len(q) - 4 if done else None
    return row


def load_scores(end: pd.Timestamp) -> int:
    """Quarter scores and ESPN's game ids, for every date with a game we don't have a final score for."""
    games = _all_games()
    have = db.read_sql("SELECT game_id FROM tot.game_score WHERE home_reg_pts IS NOT NULL")["game_id"]
    need = games[~games["game_id"].isin(have) & (games["game_date"] <= end)]
    # Only ask again about old games once (dbo.schedule includes a few games that were never played).
    asked = db.read_sql("SELECT game_id FROM tot.fetched WHERE dataset = 'scores'")["game_id"]
    recent = need["game_date"] >= end - pd.Timedelta(days=10)
    need = need[recent | ~need["game_id"].isin(asked)]
    if need.empty:
        return 0
    dates = sorted(need["game_date"].dt.strftime("%Y%m%d").unique())
    logger.info(f"scores: {len(need)} games on {len(dates)} dates")
    with ThreadPoolExecutor(WORKERS) as pool:
        pages = list(pool.map(lambda d: get_json(f"{SITE}/scoreboard", {"dates": d, "limit": 100}), dates))
    rows = [r for p in pages if p for r in map(_parse_event, p["events"]) if r]
    e = pd.DataFrame(rows).drop_duplicates("espn_id")
    # Match on the two teams and the date (either way round: ESPN and the NBA can disagree about
    # who is "home" on a neutral court).
    swapped = e.rename(columns=lambda c: c.replace("home", "~").replace("away", "home").replace("~", "away"))
    both = pd.concat([e, swapped], ignore_index=True)
    m = need.merge(both, left_on=["game_date", "home", "away"], right_on=["espn_date", "home", "away"])
    out = m[["game_id", "espn_id", "neutral_site", "home_reg_pts", "away_reg_pts", "home_h1_pts", "away_h1_pts",
             "home_pts", "away_pts", "ot_periods"]].drop_duplicates("game_id")
    out = out.astype(object).where(out.notna(), None)
    n = db.upsert(out, "game_score", ["game_id"])
    db.upsert(need[["game_id"]].assign(dataset="scores", n_rows=need["game_id"].isin(out["game_id"]).astype(int)),
              "fetched", ["game_id", "dataset"])
    logger.info(f"scores: matched {n} of {len(need)}")
    return n


# ------------------------------------------------------------------ odds
def american_to_decimal(a) -> float | None:
    """-110 -> 1.909, +150 -> 2.5. None for anything that isn't American odds."""
    try:
        a = float(str(a).replace("EVEN", "100"))
    except (TypeError, ValueError):
        return None
    if a <= -100:
        return round(1 + 100 / -a, 4)
    return round(1 + a / 100, 4) if a >= 100 else None


def _number(x) -> float | None:
    try:
        return float(str(x).lstrip("ouOU"))
    except (TypeError, ValueError):
        return None


def parse_odds(item: dict) -> dict:
    home, away = item.get("homeTeamOdds") or {}, item.get("awayTeamOdds") or {}
    opened = item.get("open") or {}
    return {
        "provider": item["provider"]["name"][:80],
        "total": _number(item.get("overUnder")), "home_spread": _number(item.get("spread")),
        "over_odds": american_to_decimal(item.get("overOdds")), "under_odds": american_to_decimal(item.get("underOdds")),
        "home_ml": american_to_decimal(home.get("moneyLine")), "away_ml": american_to_decimal(away.get("moneyLine")),
        "total_open": _number((opened.get("total") or {}).get("american")),
        "home_spread_open": _number(((home.get("open") or {}).get("pointSpread") or {}).get("american")),
    }


def _fetch_odds(espn_id: str) -> list:
    j = get_json(f"{CORE}/events/{espn_id}/competitions/{espn_id}/odds", {"limit": 50})
    rows = [parse_odds(i) for i in (j or {}).get("items", []) if i.get("provider")]
    # "Live Odds" are in-play prices: they already know the score.
    return [r for r in rows if "live" not in r["provider"].lower()]


def _fetch_officials(espn_id: str) -> list:
    j = get_json(f"{CORE}/events/{espn_id}/competitions/{espn_id}/officials")
    return [{"official": i["fullName"][:80]} for i in (j or {}).get("items", []) if i.get("fullName")]


def _load_per_game(dataset: str, fetch, table: str, keys: list, games: pd.DataFrame, batch: int = 400) -> int:
    total = 0
    for start in range(0, len(games), batch):
        part = games.iloc[start:start + batch]
        with ThreadPoolExecutor(WORKERS) as pool:
            results = list(pool.map(fetch, part["espn_id"]))
        rows = [{"game_id": g, **r} for g, rs in zip(part["game_id"], results) for r in rs]
        if rows:
            df = pd.DataFrame(rows)
            total += db.upsert(df.astype(object).where(df.notna(), None), table, keys)
        db.upsert(part[["game_id"]].assign(dataset=dataset, n_rows=[len(r) for r in results]),
                  "fetched", ["game_id", "dataset"])
        logger.info(f"{dataset}: {start + len(part)} of {len(games)} games")
    return total


def _finished_not_fetched(dataset: str) -> pd.DataFrame:
    return db.read_sql("""
        SELECT g.game_id, g.espn_id FROM tot.game_score AS g
        WHERE g.home_reg_pts IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM tot.fetched AS f WHERE f.game_id = g.game_id AND f.dataset = :d)
        ORDER BY g.game_id DESC""", {"d": dataset})


def load_odds() -> int:
    """Closing lines of finished games (upcoming games: see upcoming_odds)."""
    return _load_per_game("odds", _fetch_odds, "odds", ["game_id", "provider"], _finished_not_fetched("odds"))


def load_officials() -> int:
    return _load_per_game("officials", _fetch_officials, "official", ["game_id", "official"],
                          _finished_not_fetched("officials"))


def load_upcoming(start: pd.Timestamp, end: pd.Timestamp) -> None:
    """Current lines and (once announced, about 9am US Eastern on game day) referees for games not started."""
    games = _all_games()
    games = games[games["game_date"].between(start, end)]
    if games.empty:
        return
    rows = []
    for d in sorted(games["game_date"].dt.strftime("%Y%m%d").unique()):
        page = get_json(f"{SITE}/scoreboard", {"dates": d, "limit": 100})
        for e in (page or {}).get("events", []):
            if e["status"]["type"]["state"] == "pre":
                rows.append(_parse_event(e))
    if not rows:
        return
    e = pd.DataFrame(rows)
    m = games.merge(e, left_on=["game_date", "home", "away"], right_on=["espn_date", "home", "away"])
    db.upsert(m[["game_id", "espn_id", "neutral_site"]], "game_score", ["game_id"])
    for fetch, table, keys in [(_fetch_odds, "odds", ["game_id", "provider"]),
                               (_fetch_officials, "official", ["game_id", "official"])]:
        out = [{"game_id": g, **r} for g, i in zip(m["game_id"], m["espn_id"]) for r in fetch(i)]
        if out:
            df = pd.DataFrame(out)
            db.upsert(df.astype(object).where(df.notna(), None), table, keys)
        logger.info(f"upcoming {table}: {len(out)} rows for {len(m)} games")


# ------------------------------------------------------------------ injuries
def load_injuries() -> int:
    """Today's injury report, saved as a snapshot (what was known when the prediction was made)."""
    page = get_json(f"{SITE}/injuries")
    teams = db.read_sql("SELECT team_id, full_name FROM dbo.team")
    ids = dict(zip(teams["full_name"], teams["team_id"])) | {"LA Clippers": 1610612746, "Los Angeles Clippers": 1610612746}
    now, rows = pd.Timestamp.now("UTC").tz_localize(None).floor("s"), []
    for t in (page or {}).get("injuries", []):
        if t["displayName"] not in ids:
            logger.warning(f"injuries: unknown team {t['displayName']}")
            continue
        for i in t["injuries"]:
            rows.append({"snapshot_at": now, "team_id": ids[t["displayName"]], "player": i["athlete"]["displayName"][:80],
                         "status": (i.get("status") or "")[:40], "detail": (i.get("shortComment") or "")[:400],
                         "reported_at": pd.Timestamp(i["date"]).tz_convert("UTC").tz_localize(None)})
    logger.info(f"injuries: {len(rows)} players listed")
    return db.upsert(pd.DataFrame(rows), "injury", ["snapshot_at", "team_id", "player"]) if rows else 0


# ------------------------------------------------------------------ every player's box score
def load_players() -> int:
    """All players, one request per season part. Skips finished seasons already loaded."""
    from nba_api.stats.endpoints import PlayerGameLogs
    have = db.read_sql("""
        SELECT t.season, t.season_type, COUNT(DISTINCT t.game_id) AS games, COUNT(DISTINCT p.game_id) AS loaded
        FROM dbo.team_game_log AS t LEFT JOIN tot.player_game AS p ON p.game_id = t.game_id
        GROUP BY t.season, t.season_type ORDER BY t.season""")
    total = 0
    for r in have[have["loaded"] < have["games"]].itertuples():
        frames = {}
        for measure in ("Base", "Advanced"):
            for attempt in range(4):
                try:
                    frames[measure] = PlayerGameLogs(
                        season_nullable=r.season, season_type_nullable=r.season_type,
                        measure_type_player_game_logs_nullable=measure, timeout=90).player_game_logs.get_data_frame()
                    break
                except Exception as e:  # noqa: BLE001  (nba_api raises many kinds of network error)
                    if attempt == 3:
                        raise
                    logger.warning(f"players {r.season} {measure}: {e}; retrying")
                    time.sleep(10 * 2 ** attempt)
            time.sleep(1)
        adv = frames["Advanced"][["PLAYER_ID", "GAME_ID", "OFF_RATING", "DEF_RATING", "USG_PCT", "TS_PCT", "PACE"]]
        df = frames["Base"].merge(adv, on=["PLAYER_ID", "GAME_ID"], how="left")
        out = pd.DataFrame({
            "player_id": df["PLAYER_ID"], "game_id": df["GAME_ID"], "player": df["PLAYER_NAME"].fillna("?").str[:80],
            "season": r.season, "game_date": pd.to_datetime(df["GAME_DATE"]).dt.date, "team_id": df["TEAM_ID"],
            "minutes": df["MIN"], "pts": df["PTS"], "fga": df["FGA"], "fg3a": df["FG3A"], "fta": df["FTA"],
            "oreb": df["OREB"], "dreb": df["DREB"], "ast": df["AST"], "tov": df["TOV"], "stl": df["STL"],
            "blk": df["BLK"], "pf": df["PF"], "plus_minus": df["PLUS_MINUS"], "off_rating": df["OFF_RATING"],
            "def_rating": df["DEF_RATING"], "usg_pct": df["USG_PCT"], "ts_pct": df["TS_PCT"], "pace": df["PACE"]})
        total += db.upsert(out.astype(object).where(out.notna(), None), "player_game", ["player_id", "game_id"])
        logger.info(f"players {r.season} {r.season_type}: {len(out)} rows")
    return total


def us_today() -> pd.Timestamp:
    return pd.Timestamp.now("America/New_York").tz_localize(None).normalize()


def run() -> None:
    db.ensure_schema()
    load_scores(us_today())
    load_odds()
    load_officials()
    load_players()
