"""NBA Predictor: tonight's slate, the players most likely to under-perform, and a check of
bookmaker lines against the model.

    .venv\\Scripts\\streamlit run predictor\\app.py

Reads only the files in predictor/outputs (written by `python predictor/run.py predict`), so it
never touches the database or the NBA API. The sidebar's "Update predictions" button re-runs
that command, e.g. after marking players out.
"""
import json
import re
import subprocess
import sys
import unicodedata
from datetime import datetime
from difflib import get_close_matches
from pathlib import Path

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

HERE = Path(__file__).resolve().parent
OUT = HERE / "outputs"
LOCAL_TZ = "Australia/Sydney"
UNDER_SHARE = 0.8

# Reference data-viz palette, dark-mode steps (matches .streamlit/config.toml).
BLUE = "#338ced"
NEUTRAL = "#8a8983"
MUTED_BAR = "#4a4a48"
INK_2 = "#9c9c9c"
GRID = "#303030"
SURFACE = "#191919"
SEQ = ["#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0f4a96"]   # one hue, light -> dark
STATUS = {"High": "#dc3c3d", "Elevated": "#fbb315", "Value": "#0aac23"}
# Scorers worth listing on the slate: low scorers swing a lot anyway.
WATCH_MIN_USUAL = 8

st.set_page_config(page_title="NBA Predictor", page_icon=":material/sports_basketball:", layout="wide")
st.markdown("""<style>
.block-container { padding-top: 1.6rem; max-width: 1400px; }
h1 { font-size: 1.7rem !important; font-weight: 650 !important; letter-spacing: -0.01em; }
h3 { font-size: 1.05rem !important; font-weight: 600 !important; }
[data-testid="stMetricValue"] { font-size: 1.55rem; }
[data-testid="stMetricLabel"] p { color: #9c9c9c; font-size: 0.8rem; text-transform: uppercase; letter-spacing: .04em; }
.pill { display:inline-block; padding:1px 8px; border-radius:999px; font-size:0.75rem; font-weight:600; }
.muted { color:#9c9c9c; font-size:0.85rem; }
.team { font-size:1.15rem; font-weight:650; }
.score { font-size:1.9rem; font-weight:700; line-height:1.05; font-variant-numeric: tabular-nums; }
.vs { color:#9c9c9c; font-size:0.8rem; text-align:center; padding-top:.6rem; }
</style>""", unsafe_allow_html=True)


# ---------------------------------------------------------------- data

@st.cache_data(ttl=300)
def load():
    if not (OUT / "player_predictions.parquet").exists():
        return None
    d = {}
    for name in ["team_predictions", "player_predictions", "player_grid", "player_recent", "league_table",
                 "season_logs", "track_record", "bet_results"]:
        p = OUT / f"{name}.parquet"
        d[name] = pd.read_parquet(p) if p.exists() else pd.DataFrame()
    for name in ["metrics", "prediction_info"]:
        p = OUT / f"{name}.json"
        d[name] = json.loads(p.read_text()) if p.exists() else {}
    for name in ["patterns_single", "patterns_form_defence", "feature_importance", "feature_group_importance"]:
        p = OUT / f"{name}.csv"
        d[name] = pd.read_csv(p) if p.exists() else pd.DataFrame()
    return d


D = load()
if D is None or "prob_under_usual" not in D["player_predictions"]:
    st.title("NBA Predictor")
    st.warning("No predictions from the current models yet. Run `.venv\\Scripts\\python.exe predictor\\run.py all`.")
    st.stop()

teams = D["team_predictions"].assign(day=lambda x: pd.to_datetime(x["game_date"]).dt.date)
players = D["player_predictions"].assign(day=lambda x: pd.to_datetime(x["game_date"]).dt.date)
grid = D["player_grid"].set_index(["game_id", "player_id"])
info, metrics = D["prediction_info"], D["metrics"]


def p_under(game_id, player_id, line: float) -> float:
    """The model's chance he scores under `line` (points are whole numbers: under 18 = 17 or fewer)."""
    if (game_id, player_id) not in grid.index or line != line:
        return float("nan")
    i = int(np.clip(np.ceil(line) - 1, 0, grid.shape[1] - 1))
    return float(grid.loc[(game_id, player_id)].iloc[i])


def pill(text: str, colour: str | None) -> str:
    if not colour:
        return f'<span class="pill" style="background:#2e2e2c;color:#efefef">{text}</span>'
    ink = "#0b0b0b" if colour in (STATUS["Elevated"], STATUS["Value"]) else "#ffffff"
    return f'<span class="pill" style="background:{colour};color:{ink}">{text}</span>'


def tipoff(ts) -> str:
    if pd.isna(ts):
        return ""
    t = pd.Timestamp(ts).tz_localize("America/New_York")
    return f"{t.tz_convert(LOCAL_TZ):%a %d %b, %I:%M %p} Sydney · {t:%I:%M %p} ET"


def pct(x) -> str:
    return "–" if x != x else f"{x:.0%}"


# ---------------------------------------------------------------- sidebar: day, who's out, refresh

days = sorted(teams["day"].unique())
with st.sidebar:
    st.markdown("### NBA Predictor")
    day = st.selectbox("US game date", days, format_func=lambda d: f"{d:%a %d %b %Y}", key="day")
    st.caption(f"Games to {info.get('data_to', '?')} · predicted {info.get('predicted_at', '?')[:16].replace('T', ' ')}"
               f" · models trained {metrics.get('trained_at', '?')[:10]}")
    st.divider()
    st.markdown("**Who's out**")
    st.caption("There's no injury feed. Players who missed their team's last 2 games are treated as out. "
               "Add anyone else ruled out, then update: their teammates' predictions go up.")
    pool = players.sort_values("baseline_pts", ascending=False)
    labels_out = {int(r.player_id): f"{r.player} ({r.team})" for r in pool.itertuples()}
    marked = st.multiselect("Also out", list(labels_out), default=[i for i in info.get("marked_out", []) if i in labels_out],
                            format_func=labels_out.get, label_visibility="collapsed", placeholder="Choose players")
    if st.button("Update predictions", type="primary", width="stretch"):
        (OUT / "manual_out.json").write_text(json.dumps({"date": str(datetime.now().date()), "player_ids": marked}))
        with st.spinner("Re-running the models (about a minute)…"):
            res = subprocess.run([sys.executable, str(HERE / "run.py"), "predict"], cwd=HERE.parent,
                                 capture_output=True, text=True)
        if res.returncode == 0:
            st.cache_data.clear()
            st.rerun()
        st.error("The update failed:\n\n" + res.stderr[-1500:])

day_teams = teams[teams["day"] == day]
day_players = players[players["day"] == day]


def player_table(df: pd.DataFrame, height="auto", rank=True):
    """Ranked players. Chances are shown as whole percentages; # is the order in this table."""
    view = df.assign(
        n=np.arange(1, len(df) + 1),
        name=np.where(df["status"] == "Available", df["player"], df["player"] + " · " + df["status"].str.lower()),
        range=df["pts_p10"].map("{:.0f}".format) + "–" + df["pts_p90"].map("{:.0f}".format),
        risk_label=np.where(df["risk"].isin(["High", "Elevated"]), df["risk"], ""),
        under_pct=df["under_prob"] * 100, usual_pct=df["prob_under_usual"] * 100)
    cols = (["n"] if rank else []) + [
        "name", "team", "opp", "risk_label", "under_pct", "usual_pct", "baseline_pts", "pred_pts",
        "exp_shortfall", "range", "tags"]
    st.dataframe(view[cols], hide_index=True, width="stretch", height=height, column_config={
        "n": st.column_config.NumberColumn("#", format="%d", width=40),
        "name": st.column_config.TextColumn("Player", width="medium"), "team": "Team", "opp": "Opp",
        "risk_label": st.column_config.TextColumn("Risk", width="small"),
        "under_pct": st.column_config.ProgressColumn("Under 80% of usual", format="%.0f%%", min_value=0,
                                                     max_value=100, help="Chance he scores under 80% of his usual"),
        "usual_pct": st.column_config.NumberColumn("Under usual", format="%.0f%%",
                                                   help="Chance he scores under his season average"),
        "baseline_pts": st.column_config.NumberColumn("Usual", format="%.1f", help="Season average going in"),
        "pred_pts": st.column_config.NumberColumn("Expected", format="%.1f", help="Stacked ensemble of 5 models"),
        "exp_shortfall": st.column_config.NumberColumn("Below usual", format="%+.1f",
                                                       help="Usual minus expected: positive = expected to fall short"),
        "range": st.column_config.TextColumn("Range", help="10th to 90th percentile: 8 nights in 10 land in here"),
        "tags": st.column_config.TextColumn("Warning signs", width="large"),
    })


def distribution_chart(row, line: float):
    """Chance of each points total, bars under the line in blue."""
    if (row["game_id"], row["player_id"]) not in grid.index:
        return
    cdf = grid.loc[(row["game_id"], row["player_id"])].to_numpy()
    pmf = np.diff(np.concatenate([[0.0], cdf]))
    top = int(min(len(pmf) - 1, max(row["pts_p90"] + 10, line + 6)))
    d = pd.DataFrame({"pts": np.arange(top + 1), "p": pmf[:top + 1]})
    d["side"] = np.where(d["pts"] < line, f"Under {line:g}", f"{line:g} or more")
    chart = alt.Chart(d).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3, stroke=SURFACE, strokeWidth=1).encode(
        x=alt.X("pts:O", title="Points", axis=alt.Axis(labelAngle=0, values=list(range(0, top + 1, 5)), grid=False)),
        y=alt.Y("p:Q", title=None, axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=4)),
        color=alt.Color("side:N", scale=alt.Scale(domain=[f"Under {line:g}", f"{line:g} or more"],
                                                  range=[BLUE, MUTED_BAR]),
                        legend=alt.Legend(title=None, orient="top", direction="horizontal")),
        tooltip=[alt.Tooltip("pts:O", title="Points"), alt.Tooltip("p:Q", title="Chance", format=".1%")])
    st.altair_chart(chart.properties(height=220, title=alt.TitleParams(
        f"Chance of each points total · under {line:g}: {p_under(row['game_id'], row['player_id'], line):.0%}",
        color=INK_2, fontSize=12, anchor="start")), width="stretch")


def recent_chart(player_id: int, usual: float):
    games = D["player_recent"][D["player_recent"]["player_id"] == player_id].copy()
    if games.empty:
        return
    games["label"] = pd.to_datetime(games["game_date"]).dt.strftime("%d %b") + " " + games["opp"]
    base = alt.Chart(games).encode(x=alt.X("game_date:T", title=None, axis=alt.Axis(format="%d %b", grid=False)))
    line = base.mark_line(color=BLUE, strokeWidth=2).encode(
        y=alt.Y("pts:Q", title=None, axis=alt.Axis(gridColor=GRID, tickCount=5)))
    dots = base.mark_circle(color=BLUE, size=80, stroke=SURFACE, strokeWidth=2, opacity=1).encode(
        y="pts:Q", tooltip=[alt.Tooltip("label:N", title="Game"), alt.Tooltip("pts:Q", title="Points"),
                            alt.Tooltip("minutes:Q", title="Minutes", format=".0f"),
                            alt.Tooltip("fga:Q", title="Shots"), alt.Tooltip("wl:N", title="Result")])
    rule = alt.Chart(pd.DataFrame({"y": [usual]})).mark_rule(color=NEUTRAL, strokeDash=[4, 4]).encode(y="y:Q")
    st.altair_chart((rule + line + dots).properties(height=220, title=alt.TitleParams(
        "Points, last 10 games (dashed: his usual)", color=INK_2, fontSize=12, anchor="start")), width="stretch")


def player_detail(row):
    risk_colour = STATUS.get(row["risk"])
    st.markdown(f"#### {row['player']} <span class='muted'>{row['team']} {'vs' if row['is_home'] else '@'} "
                f"{row['opp']} · {row['status']}</span> &nbsp;{pill(row['risk'] + ' risk', risk_colour)}",
                unsafe_allow_html=True)
    k = st.columns(5)
    k[0].metric("Expected", f"{row['pred_pts']:.1f}")
    k[1].metric("Usual", f"{row['baseline_pts']:.1f}")
    k[2].metric("Range (8 in 10)", f"{row['pts_p10']:.0f}–{row['pts_p90']:.0f}")
    k[3].metric("Under usual", pct(row["prob_under_usual"]))
    k[4].metric(f"Under {row['under_80_line']:g}", pct(row["under_prob"]), help="Under 80% of his usual")
    c1, c2 = st.columns(2)
    with c1:
        line = st.number_input("Line", min_value=0.5, max_value=70.5, step=1.0,
                               value=float(np.floor(row["baseline_pts"]) + 0.5), format="%.1f", key=f"line_{row['player_id']}")
        distribution_chart(row, line)
    with c2:
        recent_chart(int(row["player_id"]), float(row["baseline_pts"]))
    if row["tags"]:
        st.markdown(f"**Warning signs** · {row['tags']}")
    if row["model_reasons"]:
        st.markdown(f"**What the model weighed most** · {row['model_reasons']}")
    with st.expander("Each model's prediction, and the matchup numbers"):
        names = {"xgboost": "XGBoost", "lightgbm": "LightGBM", "catboost": "CatBoost", "random_forest": "Random forest",
                 "elastic_net": "ElasticNet"}
        m = pd.DataFrame([{"Model": v, "Points": row[f"pts_{k}"]} for k, v in names.items()]
                         + [{"Model": "Stacked ensemble", "Points": row["pred_pts"]}])
        a, b = st.columns(2)
        a.dataframe(m, hide_index=True, width="stretch",
                    column_config={"Points": st.column_config.NumberColumn(format="%.1f")})
        facts = pd.DataFrame([
            ("Last 3 / 5 / 10", f"{row['p_l3_pts']:.1f} / {row['p_l5_pts']:.1f} / {row['p_l10_pts']:.1f}"),
            ("Weighted recent average", f"{row['p_ewm_pts']:.1f}"),
            ("Minutes last 5 vs season", f"{row['p_l5_minutes']:.0f} vs {row['p_szn_minutes']:.0f}"),
            (f"vs {row['opp']} before", "no games" if not row["p_h2h_games"] else
             f"{row['p_h2h_pts']:.1f} pts in {row['p_h2h_games']:.0f} games ({row['p_h2h_resid']:+.1f} vs usual)"),
            (f"{row['opp']} vs his position, last 10", pct(row["o_pos_l10_ratio"]) + " of usual"),
            (f"{row['opp']} vs all scorers, last 10", pct(row["o_supp_l10_ratio"]) + " of usual"),
            ("Teammates out", f"{row['t_out_n']:.0f} ({row['t_out_pts']:.0f} pts a game)"),
            ("Opponent defence rank", f"#{row['opp_def_rank']:.0f}"),
        ], columns=["", "Value"])
        b.dataframe(facts, hide_index=True, width="stretch")


# ---------------------------------------------------------------- pages

def slate_page():
    st.title(f"Slate · {day:%A %d %B}")
    available = day_players[~day_players["likely_out"] & day_players["under_prob"].notna()]
    k = st.columns(4)
    k[0].metric("Games", day_teams["game_id"].nunique())
    k[1].metric("Players judged", len(available))
    k[2].metric("High risk", int((available["risk"] == "High").sum()))
    k[3].metric("Elevated risk", int((available["risk"] == "Elevated").sum()))

    records = D["league_table"].set_index("team_id").to_dict("index")
    for game_id, g in day_teams.sort_values("game_datetime_est").groupby("game_id", sort=False):
        away, home = g[g["is_home"] == 0].iloc[0], g[g["is_home"] == 1].iloc[0]
        gp = day_players[day_players["game_id"] == game_id]
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([2.2, 0.5, 2.2, 4])
            for col, t in [(c1, away), (c3, home)]:
                rec = records.get(t["team_id"], {})
                col.markdown(f"<div class='team'>{t['team']} <span class='muted'>{t['wins']:.0f}-{t['losses']:.0f}"
                             f"</span></div><div class='score'>{t['pred_pts']:.0f}</div>"
                             f"<div class='muted'>{t['win_prob']:.0%} to win · L10 {rec.get('last10_record', '?')}"
                             f" · {rec.get('streak', '')}<br>Off #{t['off_rank']:.0f} · Def #{t['def_rank']:.0f}</div>",
                             unsafe_allow_html=True)
            c2.markdown("<div class='vs'>@</div>", unsafe_allow_html=True)
            with c4:
                st.markdown(f"<span class='muted'>{tipoff(home['game_datetime_est'])} · total ≈ "
                            f"{away['pred_pts'] + home['pred_pts']:.0f} · pace ≈ "
                            f"{(away['pred_pace'] + home['pred_pace']) / 2:.0f}</span>", unsafe_allow_html=True)
                watch = gp[gp["risk"].isin(["High", "Elevated"]) & ~gp["likely_out"]
                           & (gp["baseline_pts"] >= WATCH_MIN_USUAL)].head(4)
                if watch.empty:
                    st.markdown("<span class='muted'>No 8+ point scorers flagged</span>", unsafe_allow_html=True)
                for r in watch.itertuples():
                    st.markdown(f"{pill(r.risk, STATUS.get(r.risk))} **{r.player}** <span class='muted'>{r.team} · "
                                f"expected {r.pred_pts:.1f} vs usual {r.baseline_pts:.1f} · "
                                f"{r.under_prob:.0%} under {r.under_80_line:g}</span>", unsafe_allow_html=True)
            with st.expander("Rotation and team stats"):
                player_table(gp[~gp["likely_out"]].sort_values("under_prob", ascending=False), rank=False)
                out = gp[gp["likely_out"]]
                if len(out):
                    st.caption("Out: " + ", ".join(f"{r.player} ({r.team}, {r.status.lower()})" for r in out.itertuples()))
                stats = [("pred_pts", "Points"), ("pred_fga", "Shot attempts"), ("pred_fg3a", "3-point attempts"),
                         ("pred_fta", "Free throws"), ("pred_reb", "Rebounds"), ("pred_oreb", "Offensive rebounds"),
                         ("pred_pts_paint", "Paint points"), ("pred_pts_2nd_chance", "Second-chance points"),
                         ("pred_pts_fb", "Fast-break points"), ("pred_tov", "Turnovers"), ("pred_pace", "Pace")]
                st.dataframe(pd.DataFrame([{"Predicted": n, away["team"]: away[c], home["team"]: home[c]}
                                           for c, n in stats]), hide_index=True, column_config={
                    away["team"]: st.column_config.NumberColumn(format="%.1f"),
                    home["team"]: st.column_config.NumberColumn(format="%.1f")})

    with st.expander("Standings"):
        t = D["league_table"].sort_values(["win_pct", "net_rating"], ascending=False).reset_index(drop=True)
        t.index += 1
        st.dataframe(t[["team", "wins", "losses", "win_pct", "home_record", "away_record", "last10_record", "streak",
                        "off_rating", "def_rating", "net_rating", "pace"]], width="stretch", column_config={
            "team": "Team", "wins": "W", "losses": "L", "win_pct": st.column_config.NumberColumn("Win %", format="%.3f"),
            "home_record": "Home", "away_record": "Away", "last10_record": "Last 10", "streak": "Streak",
            "off_rating": st.column_config.NumberColumn("Off rtg", format="%.1f"),
            "def_rating": st.column_config.NumberColumn("Def rtg", format="%.1f"),
            "net_rating": st.column_config.NumberColumn("Net rtg", format="%+.1f"),
            "pace": st.column_config.NumberColumn("Pace", format="%.1f")})


def rankings_page():
    st.title("Under-performance rankings")
    st.caption("Ranked by the chance of scoring under 80% of his usual (season average going in). That happens "
               "in about 1 game in 3, so 50%+ is a strong signal. 'Below usual' is the expected shortfall in points.")
    f1, f2, f3, f4 = st.columns([1.3, 2, 2, 1])
    min_usual = f1.number_input("Usual points at least", 5, 35, 10)
    team_pick = f2.multiselect("Teams", sorted(day_players["team"].unique()), placeholder="All teams")
    search = f3.text_input("Find a player", placeholder="Name")
    show_out = f4.toggle("Include out", value=False)
    df = day_players[day_players["baseline_pts"] >= min_usual]
    if team_pick:
        df = df[df["team"].isin(team_pick)]
    if search:
        df = df[df["player"].map(norm).str.contains(norm(search), regex=False)]
    if not show_out:
        df = df[~df["likely_out"]]
    df = df.sort_values("under_prob", ascending=False)
    player_table(df, height=min(38 * len(df) + 40, 560))
    if df.empty:
        return
    st.divider()
    pick = st.selectbox("Player detail", df.index, format_func=lambda i: f"{df.at[i, 'player']} ({df.at[i, 'team']})")
    player_detail(df.loc[pick])


# --- my lines

SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def norm(name: str) -> str:
    """Accent- and punctuation-insensitive name: 'Nikola Jokić' and 'nikola jokic' match."""
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z ]", " ", s).split()
    return " ".join(w for w in words if w not in SUFFIXES)


def to_decimal(odds) -> float:
    """Decimal odds from decimal (1.90) or American (-110, +120) odds."""
    if odds is None or odds != odds:
        return float("nan")
    o = float(odds)
    if o <= -100:
        return 1 + 100 / -o
    if o >= 100:
        return 1 + o / 100
    return o if o > 1 else float("nan")


LINE_RE = re.compile(r"^\s*(?P<name>.*?[A-Za-zÀ-ž.'])[\s,:\t\-]+(?:u(?:nder)?\s*)?(?P<line>\d+(?:\.\d+)?)"
                     r"(?:[\s,@\t]+(?P<odds>[+-]?\d+(?:\.\d+)?))?\s*$", re.IGNORECASE)


def lines_page():
    st.title("My lines")
    st.caption("Paste the unders you can bet on, one per line: name, line, and optionally the decimal "
               "(1.90) or American (-110) odds. The model's chance of the under is compared with the odds.")
    text = st.text_area("Lines", height=150, key="lines_text",
                        placeholder="Nikola Jokic 27.5 1.87\nJalen Brunson 25.5 -115\nDerrick White 13.5")
    if not text.strip():
        st.info("The model's chances come from its full points distribution for tonight, so any line works, "
                "not just the 80% threshold.")
        return
    pool = day_players.assign(key=day_players["player"].map(norm))
    keys = pool["key"].tolist()
    rows, unmatched = [], []
    for raw in text.splitlines():
        m = LINE_RE.match(raw)
        if not raw.strip():
            continue
        if not m:
            unmatched.append(raw.strip())
            continue
        key = norm(m["name"])
        hit = [key] if key in keys else get_close_matches(key, keys, n=1, cutoff=0.75)
        if not hit:
            unmatched.append(f"{m['name'].strip()} (not playing on {day:%d %b}?)")
            continue
        r = pool[pool["key"] == hit[0]].iloc[0]
        line, odds = float(m["line"]), to_decimal(m["odds"])
        prob = p_under(r["game_id"], r["player_id"], line)
        rows.append({"player": r["player"], "team": r["team"], "opp": r["opp"], "status": r["status"],
                     "line": line, "prob": prob, "fair": 1 / prob if prob > 0 else np.nan, "odds": odds,
                     "edge": prob * odds - 1 if odds == odds else np.nan, "expected": r["pred_pts"],
                     "usual": r["baseline_pts"], "game_id": r["game_id"], "player_id": int(r["player_id"]),
                     "game_date": r["game_date"], "likely_out": bool(r["likely_out"])})
    if unmatched:
        st.warning("Couldn't match: " + "; ".join(unmatched))
    if not rows:
        return
    res = pd.DataFrame(rows).sort_values(["edge", "prob"], ascending=False, na_position="last")
    res["prob_pct"], res["edge_pct"] = res["prob"] * 100, res["edge"] * 100
    res["verdict"] = np.select([res["likely_out"], res["edge"] >= 0.05, res["edge"] > 0, res["edge"].notna()],
                               ["Check: likely out", "Value", "Thin", "No value"], "Add odds")
    st.dataframe(res[["player", "team", "opp", "line", "prob_pct", "fair", "odds", "edge_pct", "verdict", "expected",
                      "usual", "status"]], hide_index=True, width="stretch", column_config={
        "player": "Player", "team": "Team", "opp": "Opp", "line": st.column_config.NumberColumn("Line", format="%.1f"),
        "prob_pct": st.column_config.ProgressColumn("Model: under", format="%.0f%%", min_value=0, max_value=100),
        "fair": st.column_config.NumberColumn("Fair odds", format="%.2f", help="1 ÷ the model's chance"),
        "odds": st.column_config.NumberColumn("Offered", format="%.2f"),
        "edge_pct": st.column_config.NumberColumn("Edge", format="%+.0f%%",
                                              help="Expected profit per unit staked if the model's chance is right"),
        "verdict": "Verdict", "expected": st.column_config.NumberColumn("Expected", format="%.1f"),
        "usual": st.column_config.NumberColumn("Usual", format="%.1f"), "status": "Status"})
    st.caption("Value = the model's chance beats the odds by 5%+. Bookmakers know tonight's injury news and "
               "the model doesn't, so treat value on a player with a questionable status with suspicion. "
               "Check the Track record page before staking real money: it shows whether these edges hold up.")
    if st.button("Save these lines to the track record"):
        save = res[["game_id", "player_id", "game_date", "line", "odds", "prob"]].rename(
            columns={"odds": "under_odds", "prob": "prob_under"}).assign(entered_at=datetime.now().isoformat(timespec="seconds"))
        path = OUT / "my_lines.csv"
        save.to_csv(path, mode="a", header=not path.exists(), index=False)
        st.success(f"Saved {len(save)} lines. They're graded after the games are loaded (next `run.py predict`).")


# --- players

LOG_STATS = {"pts": "Points", "minutes": "Minutes", "fga": "Shot attempts", "fg3a": "3-point attempts",
             "fta": "Free-throw attempts", "reb": "Rebounds", "ast": "Assists", "tov": "Turnovers",
             "plus_minus": "Plus/minus", "ts_pct": "True shooting %", "usg_pct": "Usage rate"}


def averages(g: pd.DataFrame) -> dict:
    """Per-game averages; shooting percentages from totals (made / attempted), as the NBA does."""
    def share(made, att):
        return g[made].sum() / g[att].sum() if g[att].sum() else float("nan")
    return {"GP": len(g), "MIN": g["minutes"].mean(), "PTS": g["pts"].mean(), "REB": g["reb"].mean(),
            "AST": g["ast"].mean(), "STL": g["stl"].mean(), "BLK": g["blk"].mean(), "TOV": g["tov"].mean(),
            "FGA": g["fga"].mean(), "FG%": share("fgm", "fga"), "3P%": share("fg3m", "fg3a"),
            "FT%": share("ftm", "fta"), "+/-": g["plus_minus"].mean()}


def players_page():
    logs = D["season_logs"]
    st.title("Players")
    if logs.empty:
        st.warning("No season logs yet. Run `.venv\\Scripts\\python.exe predictor\\run.py predict`.")
        return
    logs = logs.assign(game_date=pd.to_datetime(logs["game_date"]))
    latest = logs.sort_values("game_date").groupby("player_id").tail(1).set_index("player_id")
    ppg = logs.groupby("player_id")["pts"].mean()
    c1, c2 = st.columns([1, 2])
    team = c1.selectbox("Team", ["All teams"] + sorted(latest["team"].unique()), key="log_team")
    pool = latest if team == "All teams" else latest[latest["team"] == team]
    ids = ppg.loc[pool.index].sort_values(ascending=False).index.tolist()
    pid = c2.selectbox("Player (by points per game)", ids, key="log_player",
                       format_func=lambda i: f"{latest.at[i, 'player']} ({latest.at[i, 'team']}) · {ppg[i]:.1f} ppg")
    if pid is None:
        return
    season = logs[logs["player_id"] == pid].sort_values("game_date")

    nxt = players[players["player_id"] == pid].sort_values("game_date")
    if not nxt.empty:
        n = nxt.iloc[0]
        with st.container(border=True):
            st.markdown(f"<span class='muted'>Next game · {n['day']:%a %d %b}</span>", unsafe_allow_html=True)
            player_detail(n)

    f1, f2, f3, f4 = st.columns(4)
    venue = f1.segmented_control("Venue", ["All", "Home", "Away"], default="All", key="log_venue")
    result = f2.segmented_control("Result", ["All", "Wins", "Losses"], default="All", key="log_result")
    span = f3.selectbox("Games", ["Whole season", "Last 5", "Last 10", "Last 20"], key="log_span")
    opps = f4.multiselect("Opponent", sorted(season["opp"].unique()), key="log_opp", placeholder="Any")
    g = season
    if venue and venue != "All":
        g = g[g["is_home"] == (1 if venue == "Home" else 0)]
    if result and result != "All":
        g = g[g["wl"] == ("W" if result == "Wins" else "L")]
    if opps:
        g = g[g["opp"].isin(opps)]
    if span != "Whole season":
        g = g.tail(int(span.split()[1]))
    if g.empty:
        st.info("No games match those filters.")
        return

    avg = averages(g)
    for col, (k, v) in zip(st.columns(len(avg)), avg.items()):
        col.metric(k, f"{v:.0f}" if k == "GP" else f"{v:.1%}" if k.endswith("%") else f"{v:+.1f}" if k == "+/-"
                   else f"{v:.1f}")

    stat = st.selectbox("Chart", list(LOG_STATS), format_func=LOG_STATS.get, key="log_stat")
    is_pct = stat in ("ts_pct", "usg_pct")
    chart_df = g.assign(label=g["game_date"].dt.strftime("%d %b") + " " + np.where(g["is_home"] == 1, "vs ", "@ ") + g["opp"])
    mean = float(chart_df[stat].mean())
    base = alt.Chart(chart_df).encode(x=alt.X("game_date:T", title=None, axis=alt.Axis(format="%d %b", grid=False)))
    line = base.mark_line(color=BLUE, strokeWidth=2).encode(
        y=alt.Y(f"{stat}:Q", title=None, axis=alt.Axis(gridColor=GRID, tickCount=5, format=".0%" if is_pct else "d")))
    dots = base.mark_circle(color=BLUE, size=80, stroke=SURFACE, strokeWidth=2, opacity=1).encode(
        y=f"{stat}:Q", tooltip=[alt.Tooltip("label:N", title="Game"), alt.Tooltip("wl:N", title="Result"),
                                alt.Tooltip(f"{stat}:Q", title=LOG_STATS[stat], format=".1%" if is_pct else ".0f"),
                                alt.Tooltip("minutes:Q", title="Minutes", format=".0f")])
    rule = alt.Chart(pd.DataFrame({"y": [mean]})).mark_rule(color=NEUTRAL, strokeDash=[4, 4]).encode(y="y:Q")
    st.altair_chart((rule + line + dots).properties(height=240, title=alt.TitleParams(
        f"{LOG_STATS[stat]} by game (dashed: average, {mean:.1%})" if is_pct
        else f"{LOG_STATS[stat]} by game (dashed: average, {mean:.1f})", color=INK_2, fontSize=12, anchor="start")),
        width="stretch")

    t = g.sort_values("game_date", ascending=False).copy()
    t["date"] = t["game_date"].dt.strftime("%a %d %b")
    t["matchup"] = np.where(t["is_home"] == 1, "vs ", "@ ") + t["opp"]
    for c, (m, a) in {"fg": ("fgm", "fga"), "3p": ("fg3m", "fg3a"), "ft": ("ftm", "fta")}.items():
        t[c] = t[m].astype(int).astype(str) + "-" + t[a].astype(int).astype(str)
    st.dataframe(t[["date", "team", "matchup", "wl", "minutes", "pts", "fg", "3p", "ft", "reb", "ast", "stl", "blk",
                    "tov", "plus_minus", "ts_pct", "usg_pct"]], hide_index=True, width="stretch", column_config={
        "date": "Date", "team": "Team", "matchup": "Opp", "wl": "W/L",
        "minutes": st.column_config.NumberColumn("MIN", format="%.0f"), "pts": "PTS", "fg": "FG", "3p": "3P",
        "ft": "FT", "reb": "REB", "ast": "AST", "stl": "STL", "blk": "BLK", "tov": "TOV", "plus_minus": "+/-",
        "ts_pct": st.column_config.NumberColumn("TS%", format="percent"),
        "usg_pct": st.column_config.NumberColumn("USG%", format="percent")})
    with st.expander("Season splits"):
        splits = {"Season": season, "Last 5": season.tail(5), "Last 10": season.tail(10),
                  "Home": season[season["is_home"] == 1], "Away": season[season["is_home"] == 0],
                  "Wins": season[season["wl"] == "W"], "Losses": season[season["wl"] == "L"]}
        fmt = {k: st.column_config.NumberColumn(format="percent") for k in ("FG%", "3P%", "FT%")}
        fmt.update({k: st.column_config.NumberColumn(format="%.1f")
                    for k in ("MIN", "PTS", "REB", "AST", "STL", "BLK", "TOV", "FGA", "+/-")})
        st.dataframe(pd.DataFrame([{"Split": k, **averages(v)} for k, v in splits.items() if len(v)]),
                     hide_index=True, width="stretch", column_config=fmt)


# --- track record

def calibration_chart(df: pd.DataFrame, title: str):
    """Predicted vs actual rate per bin; on the dashed diagonal = honest probabilities."""
    diag = alt.Chart(pd.DataFrame({"x": [0, 1], "y": [0, 1]})).mark_line(color=NEUTRAL, strokeDash=[4, 4]).encode(
        x="x:Q", y="y:Q")
    dots = alt.Chart(df).mark_circle(color=BLUE, size=110, stroke=SURFACE, strokeWidth=2, opacity=1).encode(
        x=alt.X("predicted:Q", title="Model's chance", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=5)),
        y=alt.Y("actual:Q", title="How often it happened", scale=alt.Scale(domain=[0, 1]),
                axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=5)),
        tooltip=[alt.Tooltip("predicted:Q", format=".0%", title="Model said"),
                 alt.Tooltip("actual:Q", format=".0%", title="Happened"), alt.Tooltip("games:Q", format=",", title="Games")])
    st.altair_chart((diag + dots).properties(height=280, title=alt.TitleParams(
        title, color=INK_2, fontSize=12, anchor="start")), width="stretch")


def track_page():
    st.title("Track record")
    st.caption("Every saved prediction graded against what happened. This is the honest test: games the models "
               "had never seen, predicted before tip-off.")
    tr = D["track_record"]
    graded = tr[tr["played"] == 1].copy() if not tr.empty else tr
    if graded.empty:
        st.info("Nothing graded yet. Predictions are saved to SQL every run and graded once the games are loaded "
                "(the daily pipeline, then `run.py predict`).")
    else:
        judged = graded[graded["prob_under_80"].notna()]
        top = judged[judged["under_rank"] <= 10]
        k = st.columns(4)
        k[0].metric("Player games graded", f"{len(graded):,}")
        k[1].metric("Average miss (pts)", f"{graded['miss'].abs().mean():.2f}")
        k[2].metric("Top-10 picks under 80%", pct(top["was_under_80"].mean()) if len(top) else "–",
                    help=f"Everyone judged: {pct(judged['was_under_80'].mean())}")
        k[3].metric("Days", graded["game_date"].nunique())
        bins = pd.cut(judged["prob_under_80"], [0, .3, .4, .5, .6, 1])
        cal = judged.groupby(bins, observed=True).agg(predicted=("prob_under_80", "mean"),
                                                      actual=("was_under_80", "mean"), games=("pts", "size")).reset_index(drop=True)
        calibration_chart(cal, "Under 80% of usual: model's chance vs what happened")

    st.subheader("My lines")
    bets = D["bet_results"]
    if bets.empty:
        st.info("No saved lines yet. Use the My lines page and press Save.")
        return
    done = bets[bets["result"].isin(["won", "lost", "push"])]
    k = st.columns(4)
    k[0].metric("Lines graded", len(done))
    k[1].metric("Under hit rate", pct((done["result"] == "won").mean()) if len(done) else "–",
                help=f"Model expected {pct(done['prob_under'].mean())}" if len(done) else None)
    priced = done[done["under_odds"].notna()]
    k[2].metric("Profit (1 unit each)", f"{priced['profit'].sum():+.2f}" if len(priced) else "–")
    k[3].metric("Return on stake", pct(priced["profit"].sum() / len(priced)) if len(priced) else "–")
    st.dataframe(bets.sort_values("game_date", ascending=False)[
        ["game_date", "player", "line", "under_odds", "prob_under", "pts", "result", "profit"]],
        hide_index=True, width="stretch", column_config={
            "game_date": "Date", "player": "Player", "line": "Line", "under_odds": "Odds",
            "prob_under": st.column_config.NumberColumn("Model", format="percent"), "pts": "Scored",
            "result": "Result", "profit": st.column_config.NumberColumn("Profit", format="%+.2f")})


# --- model

def model_page():
    m = metrics
    st.title("How good is the model?")
    st.caption(f"Trained {m.get('trained_at', '?')[:16].replace('T', ' ')}. Learned from 2017-18 to 2023-24, "
               f"tuned and blended on {m.get('valid_season')}, tested on {m.get('test_seasons')}: games it never saw.")
    pm = m.get("player", {})
    tab1, tab2, tab3, tab4 = st.tabs(["Points", "Chances", "What drives it", "Teams & patterns"])

    with tab1:
        pts = pm.get("points", {})
        names = {"stacked_ensemble": "Stacked ensemble", "xgboost": "XGBoost", "lightgbm": "LightGBM",
                 "catboost": "CatBoost", "random_forest": "Random forest", "elastic_net": "ElasticNet",
                 "weighted_average": "Weighted recent average", "season_average": "Season average",
                 "last_5_average": "Last 5 average"}
        weights = pts.get("stack_weights", {})
        rows = [{"Model": names.get(k, k), **v, "Blend weight": f"{weights[k]:.0%}" if k in weights else ""}
                for k, v in pts.get("models", {}).items()]
        st.markdown(f"**Expected points** · {pts.get('test_mean', 0):.1f} a game on average")
        st.dataframe(pd.DataFrame(rows).sort_values("mae"), hide_index=True, width="stretch", column_config={
            "mae": st.column_config.NumberColumn("Average miss", format="%.3f", help="MAE, points"),
            "rmse": st.column_config.NumberColumn("RMSE", format="%.3f", help="Punishes big misses more"),
            "r2": st.column_config.NumberColumn("R²", format="%.3f", help="Share of the game-to-game swings explained"),
            "Blend weight": st.column_config.TextColumn(help="Share of the stacked ensemble")})
        cov = pts.get("quantile_coverage", {})
        if cov:
            st.markdown("**Quantile regression** · share of games under each predicted percentile (should match it)")
            st.dataframe(pd.DataFrame([{"Percentile": f"{float(k):.0%}", "Actually under": v * 100} for k, v in cov.items()]),
                         hide_index=True, column_config={"Actually under": st.column_config.NumberColumn(format="%.1f%%")})
        others = pm.get("targets", {})
        if others:
            st.markdown("**Other player stats** · average miss")
            label = {"xgboost": "XGBoost", "season_average": "Season average", "last_5_average": "Last 5 average"}
            st.dataframe(pd.DataFrame([{"Stat": k.replace("fga", "shot attempts").replace("reb", "rebounds")
                                        .replace("ast", "assists"), "Average": v["test_mean"],
                                        **{label.get(m, m): e for m, e in v["mae"].items()}} for k, v in others.items()]),
                         hide_index=True, width="stretch", column_config={
                             c: st.column_config.NumberColumn(format="%.2f") for c in ["Average", *label.values()]})

    with tab2:
        dist, under, rank = pm.get("distribution", {}), pm.get("under", {}), pm.get("ranking", {})
        k = st.columns(3)
        if rank:
            r = rank["under_80"]
            k[0].metric("Top 10 a day: under 80%", pct(r["hit_rate"]), help=f"Everyone: {pct(r['everyone_rate'])}")
            r = rank["under_line"]
            k[1].metric("Top 10 a day: under a typical line", pct(r["hit_rate"]), help=f"Everyone: {pct(r['everyone_rate'])}")
            r = rank["under_line_top3"]
            k[2].metric("Top 3 a day: under a typical line", pct(r["hit_rate"]), help=f"Everyone: {pct(r['everyone_rate'])}")
        st.caption("A 'typical line' stands in for a bookmaker's: half his season average plus half his last 10, "
                   "rounded to x.5. Real lines are sharper (they know injury news), so real hit rates will be lower.")
        names = {"combined": "Combined (production)", "xgboost": "XGBoost classifier", "lightgbm": "LightGBM classifier",
                 "points_grid": "From the points distribution", "base_rate": "Base rate (no model)"}
        if under:
            st.markdown("**Under 80% of usual**")
            st.dataframe(pd.DataFrame([{"Model": names.get(k, k), **v} for k, v in under["models"].items()]),
                         hide_index=True, width="stretch", column_config={
                "auc": st.column_config.NumberColumn("ROC AUC", format="%.3f", help="Ranking: 0.5 = coin flip"),
                "pr_auc": st.column_config.NumberColumn("PR AUC", format="%.3f"),
                "log_loss": st.column_config.NumberColumn("Log loss", format="%.4f", help="Lower is better"),
                "brier": st.column_config.NumberColumn("Brier", format="%.4f", help="Lower is better"),
                "rate": st.column_config.NumberColumn("Actual rate", format="percent")})
        c1, c2 = st.columns(2)
        with c1:
            if under.get("calibration"):
                calibration_chart(pd.DataFrame(under["calibration"]), "Under 80% of usual (test seasons)")
        with c2:
            if dist.get("line", {}).get("calibration"):
                calibration_chart(pd.DataFrame(dist["line"]["calibration"]), "Under a typical line (test seasons)")
        if dist:
            st.caption(f"Under a typical line: AUC {dist['line']['model']['auc']:.3f}, log loss "
                       f"{dist['line']['model']['log_loss']:.4f} vs {dist['line']['coin_flip']['log_loss']:.4f} "
                       f"for a flat guess. 10th–90th percentile range holds {pct(dist.get('range_10_90', np.nan))} "
                       f"of games (aim: 80%).")

    with tab3:
        from labels import feature_label
        grp = D["feature_group_importance"]
        which = st.segmented_control("Model", ["player_pts", "player_under"], default="player_pts",
                                     format_func={"player_pts": "Expected points", "player_under": "Under-performance"}.get)
        if not grp.empty:
            g = grp[grp["model"] == which]
            bars = alt.Chart(g).mark_bar(color=BLUE, cornerRadiusEnd=4, height=16).encode(
                x=alt.X("share:Q", title=None, axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=5)),
                y=alt.Y("group:N", sort="-x", title=None),
                tooltip=[alt.Tooltip("group:N", title="Group"), alt.Tooltip("share:Q", format=".1%", title="Share")])
            st.altair_chart(bars.properties(height=8 * 30, title=alt.TitleParams(
                "Share of the model's learning, by feature group", color=INK_2, fontSize=12, anchor="start")),
                width="stretch")
        imp = D["feature_importance"]
        if not imp.empty:
            d = imp[imp["model"] == which].head(15).assign(name=lambda x: x["feature"].map(feature_label))
            chart = alt.Chart(d).mark_bar(color=BLUE, cornerRadiusEnd=4, height=14).encode(
                x=alt.X("share:Q", title=None, axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=5)),
                y=alt.Y("name:N", sort="-x", title=None, axis=alt.Axis(labelLimit=380)),
                tooltip=[alt.Tooltip("name:N", title="Feature"), alt.Tooltip("share:Q", format=".1%", title="Share")])
            st.altair_chart(chart.properties(height=15 * 26, title=alt.TitleParams(
                "Top 15 features", color=INK_2, fontSize=12, anchor="start")), width="stretch")

    with tab4:
        win = m.get("team", {}).get("win", {})
        if win:
            st.markdown("**Who wins**")
            st.dataframe(pd.DataFrame(win).T.rename_axis("model").reset_index(), hide_index=True, width="stretch",
                         column_config={"accuracy": st.column_config.NumberColumn("Accuracy", format="percent")})
        rows = [{"stat": t, "average": v["test_mean"], **v["mae"]} for t, v in m.get("team", {}).get("targets", {}).items()]
        if rows:
            st.markdown("**Team stats** · average miss")
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        fd = D["patterns_form_defence"]
        if not fd.empty:
            st.markdown("**How often scorers under-perform, by team form and opponent defence** (all games since 2017-18)")
            fd = fd.assign(rate_txt=(fd["under_rate"] * 100).round(0).astype(int).astype(str) + "%")
            base = alt.Chart(fd).encode(
                x=alt.X("opp_defence:N", sort=["Strong defence", "Average defence", "Weak defence"], title=None,
                        axis=alt.Axis(labelAngle=0, orient="top")),
                y=alt.Y("team_form:N", sort=["Losing", "Middling", "Winning"], title="Team's last 10"))
            cells = base.mark_rect(cornerRadius=4, stroke=SURFACE, strokeWidth=2).encode(
                color=alt.Color("under_rate:Q", title="Rate", scale=alt.Scale(range=SEQ), legend=alt.Legend(format="%")),
                tooltip=[alt.Tooltip("team_form:N", title="Team"), alt.Tooltip("opp_defence:N", title="Opponent"),
                         alt.Tooltip("under_rate:Q", title="Under-perform rate", format=".1%"),
                         alt.Tooltip("games:Q", title="Player games", format=",")])
            text = base.mark_text(fontSize=13, fontWeight="bold").encode(
                text="rate_txt:N", color=alt.condition(alt.datum.under_rate > 0.36, alt.value("#ffffff"),
                                                       alt.value("#0b0b0b")))
            st.altair_chart((cells + text).properties(height=220), width="stretch")
        singles = D["patterns_single"]
        if not singles.empty:
            with st.expander("One factor at a time"):
                st.dataframe(singles[["dimension", "group", "games", "under_rate", "pts_vs_usual", "lift"]],
                             hide_index=True, width="stretch", column_config={
                    "under_rate": st.column_config.NumberColumn("Under rate", format="percent"),
                    "pts_vs_usual": st.column_config.NumberColumn("Pts vs usual", format="%+.2f"),
                    "lift": st.column_config.NumberColumn("vs overall", format="%.2f")})


st.navigation({
    "Tonight": [st.Page(slate_page, title="Slate", icon=":material/scoreboard:", default=True),
                st.Page(rankings_page, title="Rankings", icon=":material/trending_down:", url_path="rankings"),
                st.Page(lines_page, title="My lines", icon=":material/fact_check:", url_path="lines")],
    "Research": [st.Page(players_page, title="Players", icon=":material/person_search:", url_path="players"),
                 st.Page(track_page, title="Track record", icon=":material/history:", url_path="track"),
                 st.Page(model_page, title="Model", icon=":material/insights:", url_path="model")],
}).run()
