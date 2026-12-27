"""NBA Totals: the model's total for every game against the bookmaker's line, and how it is doing.

    .venv\\Scripts\\streamlit run totals\\app.py --server.port 8502

Reads only the files in totals/outputs (written by `python totals/run.py daily` and `train`).
"""
import json
from pathlib import Path

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

OUT = Path(__file__).resolve().parent / "outputs"
LOCAL_TZ = "Australia/Sydney"
BREAK_EVEN = 0.524

# Same dark palette as the predictor app (matches .streamlit/config.toml).
BLUE, ORANGE = "#3987e5", "#d95926"
NEUTRAL, INK, INK_2, GRID, SURFACE = "#8a8983", "#efefef", "#9c9c9c", "#303030", "#191919"
GOOD, WARN = "#0aac23", "#fbb315"

st.set_page_config(page_title="NBA Totals", page_icon=":material/functions:", layout="wide")
st.markdown("""<style>
.block-container { padding-top: 1.6rem; max-width: 1300px; }
h1 { font-size: 1.7rem !important; font-weight: 650 !important; letter-spacing: -0.01em; }
h3 { font-size: 1.05rem !important; font-weight: 600 !important; }
[data-testid="stMetricValue"] { font-size: 1.5rem; }
[data-testid="stMetricLabel"] p { color: #9c9c9c; font-size: 0.8rem; }
.pill { display:inline-block; padding:1px 9px; border-radius:999px; font-size:0.78rem; font-weight:600; }
.muted { color:#9c9c9c; font-size:0.85rem; }
.team { font-size:1.1rem; font-weight:650; }
.score { font-size:1.8rem; font-weight:700; line-height:1.1; font-variant-numeric: tabular-nums; }
</style>""", unsafe_allow_html=True)


@st.cache_data(ttl=120)
def load() -> dict:
    d = {}
    for n in ["upcoming", "breakdown", "grid", "players", "teams", "track_record", "backtest"]:
        p = OUT / f"{n}.parquet"
        d[n] = pd.read_parquet(p) if p.exists() else pd.DataFrame()
    for n in ["metrics", "info"]:
        p = OUT / f"{n}.json"
        d[n] = json.loads(p.read_text()) if p.exists() else {}
    p = OUT / "importance.csv"
    d["importance"] = pd.read_csv(p) if p.exists() else pd.DataFrame()
    return d


D = load()
if D["upcoming"].empty and D["track_record"].empty:
    st.title("NBA Totals")
    st.warning("No predictions yet. Run `.venv\\Scripts\\python.exe totals\\run.py train`, then `daily`.")
    st.stop()
info, metrics = D["info"], D["metrics"]


def pill(text: str, colour: str | None = None) -> str:
    bg, ink = (colour, "#0b0b0b") if colour else ("#2e2e2c", INK)
    return f'<span class="pill" style="background:{bg};color:{ink}">{text}</span>'


def pct(x, d=0) -> str:
    return "–" if x is None or x != x else f"{x:.{d}%}"


def when(ts) -> str:
    t = pd.Timestamp(ts).tz_localize("UTC")
    return f"{t.tz_convert(LOCAL_TZ):%a %d %b, %I:%M %p} Sydney"


def title(text: str) -> alt.TitleParams:
    return alt.TitleParams(text, color=INK_2, fontSize=12, anchor="start")


def chance_over(game_id: str, pred_total: float, line: float) -> float:
    """Chance of the over at any line. Starts from the line and moves towards the model only by the share
    of the gap that has turned out to be real in past seasons (metrics: line_trust)."""
    p = D["grid"].set_index("game_id").loc[game_id].to_numpy(float)
    edges, cdf = np.arange(len(p) + 1) - 0.5, np.concatenate([[0], p.cumsum()])
    shift = (1 - metrics.get("line_trust", 0.1)) * (pred_total - line)
    half = 0.5 if float(line).is_integer() else 0.0
    over = 1 - np.interp(line + half + shift, edges, cdf)
    under = np.interp(line - half + shift, edges, cdf)
    return float(over / (over + under))


# ---------------------------------------------------------------- tonight

def distribution(r, line):
    p = D["grid"].set_index("game_id").loc[r.game_id].to_numpy(float)
    x = np.arange(len(p))
    keep = (x >= r.pred_total - 55) & (x <= r.pred_total + 55)
    d = pd.DataFrame({"total": x[keep], "p": p[keep]})
    d["bin"] = (d["total"] // 5) * 5
    d = d.groupby("bin", as_index=False)["p"].sum()
    d["label"] = d["bin"].astype(int).astype(str) + "–" + (d["bin"] + 4).astype(int).astype(str)
    d["start"], d["end"] = d["bin"] + 0.3, d["bin"] + 4.7      # a small gap between bars
    bars = alt.Chart(d).mark_bar(color=BLUE, cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
        x=alt.X("start:Q", title="Total points", scale=alt.Scale(zero=False, nice=False), axis=alt.Axis(grid=False, tickCount=8)), x2="end:Q",
        y=alt.Y("p:Q", title=None, axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=4)), y2=alt.Y2Datum(0),
        tooltip=[alt.Tooltip("label:N", title="Total"), alt.Tooltip("p:Q", title="Chance", format=".1%")])
    layers = bars
    if line == line and line is not None:
        rule = alt.Chart(pd.DataFrame({"x": [line], "t": [f"Line {line:g}"]}))
        layers = bars + rule.mark_rule(color=INK, strokeDash=[4, 4]).encode(x="x:Q") + rule.mark_text(
            color=INK, align="left", dx=5, y=8, fontSize=12).encode(x="x:Q", text="t:N")
    st.altair_chart(layers.properties(height=290, title=title("How the model sees the final total")), width="stretch")


def why_chart(game_id):
    b = D["breakdown"].set_index("game_id").loc[game_id].drop("league average")
    d = b.rename("pts").rename_axis("part").reset_index()
    d = d[d["pts"].abs() >= 0.1].sort_values("pts", key=abs, ascending=False)
    d["sign"], d["txt"] = np.where(d["pts"] > 0, "Adds points", "Takes points off"), d["pts"].map("{:+.1f}".format)
    d["end"] = d["pts"].clip(lower=0)
    base = alt.Chart(d).encode(y=alt.Y("part:N", sort=d["part"].tolist(), title=None, axis=alt.Axis(labelLimit=200, labelOverlap=False)))
    bars = base.mark_bar(height=14, cornerRadiusEnd=4).encode(
        x=alt.X("pts:Q", title="Points", axis=alt.Axis(gridColor=GRID, tickCount=5)),
        color=alt.Color("sign:N", scale=alt.Scale(domain=["Adds points", "Takes points off"], range=[BLUE, ORANGE]),
                        legend=alt.Legend(title=None, orient="top")),
        tooltip=[alt.Tooltip("part:N", title="From"), alt.Tooltip("txt:N", title="Points")])
    lg = D["breakdown"].set_index("game_id").loc[game_id, "league average"]
    st.altair_chart((bars + base.mark_text(color=INK, align="left", dx=6, fontSize=11).encode(
        x="end:Q", text="txt:N")).properties(
        height=26 * len(d) + 125, title=title(f"From the league average of {lg:.0f} to this game's total")), width="stretch")


def matchup_table(r):
    t = D["teams"].set_index("team")
    rank = {"adj_off": t["adj_off"].rank(ascending=False), "adj_def": t["adj_def"].rank(), "adj_pace": t["adj_pace"].rank(ascending=False)}
    streak = lambda s: f"Won {s:.0f}" if s > 0 else f"Lost {-s:.0f}" if s < 0 else "–"  # noqa: E731
    rows = {}
    for s, tm in [("a", r.a_team), ("h", r.h_team)]:
        g = lambda c, s=s: getattr(r, f"{s}_{c}")  # noqa: E731
        x = t.loc[tm]
        rows[tm] = {
            "Record": f"{x['wins']}-{x['played'] - x['wins']}", "Streak": streak(g("streak")),
            "Offence rating": f"{x['adj_off']:+.1f}  (#{rank['adj_off'][tm]:.0f})",
            "Defence rating (lower = better)": f"{x['adj_def']:+.1f}  (#{rank['adj_def'][tm]:.0f})",
            "Pace": f"{x['adj_pace']:+.1f}  (#{rank['adj_pace'][tm]:.0f})",
            "Points scored: season / last 5": f"{x['pts']:.1f} / {x['pts_l5']:.1f}",
            "Game total: season / last 5": f"{x['total']:.1f} / {x['total_l5']:.1f}",
            "Offence last 5 vs season": f"{g('hot_off'):+.1f}",
            "Overs this season": pct(x["overs"]),
            "Rest days": f"{g('rest'):.0f}" + (" · b2b" if g("b2b") else "") + (" · 3 in 4 nights" if g("in4") else ""),
            "Travel": f"{g('travel_km'):,.0f} km",
            "Coach": f"{g('coach')} ({g('coach_games'):.0f} gms)" if g("coach_games") < 164 else g("coach")}
    st.dataframe(pd.DataFrame(rows).rename_axis("").reset_index(), hide_index=True, width="stretch", height="content")


def game_card(r):
    has = r.line == r.line and r.line is not None
    with st.container(border=True):
        c = st.columns([1.5, 1.5, 1.6, 1.6, 2.6])
        for col, tm, pts, wp in [(c[0], r.a_team, r.pred_away, 1 - r.home_win_prob), (c[1], r.h_team, r.pred_home, r.home_win_prob)]:
            col.markdown(f"<div class='team'>{'@ ' if tm == r.h_team else ''}{tm}</div><div class='score'>{pts:.0f}</div>"
                         f"<div class='muted'>{wp:.0%} to win</div>", unsafe_allow_html=True)
        c[2].markdown(f"<div class='muted'>Model total</div><div class='score'>{r.pred_total:.1f}</div>"
                      f"<div class='muted'>8 in 10: {r.low10}–{r.high90}</div>", unsafe_allow_html=True)
        opened = f"opened {r.line_open:g}" if r.line_open == r.line_open and r.line_open else ""
        c[3].markdown(f"<div class='muted'>Bookmaker</div><div class='score'>{f'{r.line:g}' if has else '–'}</div>"
                      f"<div class='muted'>{opened if has else 'no line yet'}</div>", unsafe_allow_html=True)
        if has:
            side = r.p_over if r.pick == "Over" else 1 - r.p_over
            c[4].markdown(f"{pill(f'{r.pick} · {r.tier}', GOOD if r.tier == 'Big gap' else WARN if r.tier == 'Small gap' else None)}"
                          f"<br><span style='font-size:1.05rem;font-weight:600'>{abs(r.gap):.1f} points "
                          f"{'above' if r.gap > 0 else 'below'} the line</span><br>"
                          f"<span class='muted'>Honest chance: {side:.0%} · {when(r.tip_utc)}</span>", unsafe_allow_html=True)
        else:
            c[4].markdown(f"{pill('Waiting for a line')}<br><span class='muted'>{when(r.tip_utc)}</span>", unsafe_allow_html=True)
        for tm, names in [(r.a_team, r.away_out), (r.h_team, r.home_out)]:
            if names:
                st.markdown(f"<span class='muted'><b>{tm} missing:</b> {names}</span>", unsafe_allow_html=True)
        with st.expander("Why, matchup, and check your own line"):
            a, b = st.columns(2)
            with a:
                why_chart(r.game_id)
                matchup_table(r)
            with b:
                x, y, z = st.columns(3)
                line = x.number_input("Your line", 150.0, 300.0, float(r.line if has else round(r.pred_total * 2) / 2), 0.5, key=f"l{r.game_id}")
                oo = y.number_input("Over odds", 1.01, 10.0, 1.90, 0.01, key=f"o{r.game_id}")
                uo = z.number_input("Under odds", 1.01, 10.0, 1.90, 0.01, key=f"u{r.game_id}")
                p = chance_over(r.game_id, r.pred_total, line)
                rows = [{"Side": s, "Chance": q * 100, "Fair odds": 1 / q, "Expected return": (q * o - 1) * 100}
                        for s, q, o in [("Over", p, oo), ("Under", 1 - p, uo)]]
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
                    "Chance": st.column_config.NumberColumn(format="%.1f%%"), "Fair odds": st.column_config.NumberColumn(format="%.2f"),
                    "Expected return": st.column_config.NumberColumn(format="%+.1f%%", help="Average profit per $1 staked at your odds")})
                if max(x_["Expected return"] for x_ in rows) <= 0:
                    st.caption("No value at these odds: the bookmaker's margin is bigger than the model's edge.")
                distribution(r, line)


def tonight():
    u = D["upcoming"]
    st.title("Totals: the model against the bookmaker")
    if u.empty:
        st.info("No upcoming games in the last run.")
        return
    u = u.assign(day=pd.to_datetime(u["game_date"]).dt.date)
    day = st.segmented_control("US game date", sorted(u["day"].unique()), default=min(u["day"]), format_func=lambda d: f"{d:%a %d %b}") or min(u["day"])
    g = u[u["day"] == day]
    lined = g[g["line"].notna()]
    k = st.columns(4)
    k[0].metric("Games", len(g))
    k[1].metric("With a line", len(lined))
    k[2].metric("Big gaps (3+ points)", int((lined["tier"] == "Big gap").sum()))
    k[3].metric("Average gap", f"{lined['gap'].abs().mean():.1f} pts" if len(lined) else "–")
    st.caption(f"Updated {when(info.get('predicted_at'))} · results to {info.get('data_to')} · lines from DraftKings via ESPN. "
               "A gap is a disagreement, not a sure thing: against closing lines the model has only broken even before the bookmaker's margin.")
    g = g.assign(o=g["gap"].abs().fillna(-1)) if st.toggle("Biggest gaps first", value=True) else g.assign(o=0)
    for r in g.sort_values(["o", "tip_utc"], ascending=[False, True]).itertuples():
        game_card(r)


# ---------------------------------------------------------------- track record

def track():
    st.title("Track record")
    st.caption("Every prediction made before tip-off, next to what happened. Frozen when the game starts, so nothing here can be "
               "changed afterwards. This is the only test that counts.")
    t = D["track_record"]
    done = t[t["total"].notna()] if len(t) else t
    if done.empty:
        st.info(f"{len(t)} predictions saved, none finished yet. Results appear here after the next daily update.")
    else:
        b = done[done["result"].notna()]
        settled = b[b["result"] != "push"]
        k = st.columns(5)
        k[0].metric("Games graded", len(done))
        k[1].metric("Average miss: model", f"{done['miss'].abs().mean():.1f}")
        k[2].metric("Average miss: bookmaker", f"{b['line_miss'].abs().mean():.1f}" if len(b) else "–")
        k[3].metric("Winner picked right", pct(done["winner_right"].mean()))
        k[4].metric("Line moved our way", pct((b["line_value"] > 0).sum() / max((b["line_value"] != 0).sum(), 1)) if len(b) else "–",
                    help="Of the games where the line moved after our prediction. Staying above 50% is the earliest sign of a real edge.")
        rows = []
        for name, x in [("All games", settled)] + [(n, settled[settled["tier"] == n]) for n in ["Big gap", "Small gap", "Pass"]]:
            if len(x):
                rows.append({"Picks": name, "Won": int((x["result"] == "won").sum()), "Lost": int((x["result"] == "lost").sum()),
                             "Hit rate": (x["result"] == "won").mean() * 100, "Profit (units)": x["profit"].sum(), "Return": x["profit"].mean() * 100,
                             "Luck alone": f"±{196 * 0.5 / np.sqrt(len(x)):.0f}%"})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
            "Hit rate": st.column_config.NumberColumn(format="%.1f%%", help="Need about 52.4% to break even at 1.91"),
            "Profit (units)": st.column_config.NumberColumn(format="%+.2f", help="1 unit on every pick"),
            "Return": st.column_config.NumberColumn(format="%+.1f%%"),
            "Luck alone": st.column_config.TextColumn(help="How far the hit rate can wander by chance with this many picks")})
        if len(settled) < 300:
            st.caption(f"{len(settled)} picks is too few to judge: it takes 300+ before luck stops dominating.")
        by = settled.groupby("game_date", as_index=False)["profit"].sum()
        by["running"], by["date"] = by["profit"].cumsum(), pd.to_datetime(by["game_date"])
        if len(by) > 1:
            ch = alt.Chart(by).encode(x=alt.X("date:T", title=None, axis=alt.Axis(format="%d %b", grid=False, tickCount=min(len(by) - 1, 10))),
                                      y=alt.Y("running:Q", title="Units", axis=alt.Axis(gridColor=GRID, tickCount=5)),
                                      tooltip=[alt.Tooltip("date:T", format="%d %b"), alt.Tooltip("profit:Q", format="+.2f", title="That day"),
                                               alt.Tooltip("running:Q", format="+.2f", title="Running total")])
            st.altair_chart((alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=NEUTRAL, strokeDash=[4, 4]).encode(y="y:Q")
                             + ch.mark_line(color=BLUE, strokeWidth=2) + ch.mark_circle(color=BLUE, size=70, opacity=1)).properties(
                height=240, title=title("Running profit, 1 unit on every pick")), width="stretch")
    if len(t):
        st.subheader("Every prediction")
        v = t.sort_values("tip_utc", ascending=False).assign(
            game=lambda x: x["away"] + " @ " + x["home"], score=lambda x: [f"{a:.0f}-{h:.0f}" if a == a else "" for a, h in zip(x["away_pts"], x["home_pts"])],
            winner=lambda x: np.where(x["home_win_prob"] >= 0.5, x["home"], x["away"]), won=lambda x: x["winner_right"].map({1: "✓", 0: "✗"}).fillna(""),
            ot=lambda x: np.where(x["ot_periods"].fillna(0) > 0, "OT", ""))
        st.dataframe(v[["game_date", "game", "pred_total", "line", "gap", "pick", "tier", "total", "ot", "miss", "result", "profit", "line_close", "line_value",
                        "score", "winner", "won"]], hide_index=True, width="stretch", column_config={
            "game_date": "US date", "game": "Game", "pred_total": st.column_config.NumberColumn("Model", format="%.1f"),
            "line": st.column_config.NumberColumn("Line", format="%.1f"), "gap": st.column_config.NumberColumn("Gap", format="%+.1f"),
            "pick": "Pick", "tier": "Size", "total": st.column_config.NumberColumn("Actual", format="%d"), "ot": "OT",
            "miss": st.column_config.NumberColumn("Miss", format="%+.1f", help="Actual minus model"), "result": "Result",
            "profit": st.column_config.NumberColumn("Units", format="%+.2f"), "line_close": st.column_config.NumberColumn("Closing line", format="%.1f"),
            "line_value": st.column_config.NumberColumn("Line value", format="%+.1f", help="Points the line moved our way after the prediction"),
            "score": st.column_config.TextColumn("Score", help="Away-home"), "winner": "Winner pick", "won": "Right?"})


# ---------------------------------------------------------------- backtest

def backtest():
    m = metrics
    st.title("Can it beat the bookmaker?")
    if not m:
        st.info("Run `totals\\run.py train` first.")
        return
    st.caption(f"{m['vs_line']['games']:,} games from 2020-21 to now. Each was predicted by models trained only on earlier games.")
    k = st.columns(4)
    k[0].metric("Average miss: model", f"{m['vs_line']['model_mae']:.2f} pts")
    k[1].metric("Average miss: closing line", f"{m['vs_line']['line_mae']:.2f} pts")
    k[2].metric("Winners: model", pct(m["winner"]["model"]["accuracy"], 1))
    k[3].metric("Winners: bookmaker", pct(m["winner"]["bookmaker"]["accuracy"], 1))

    b = pd.DataFrame(m["bets"])
    b["which"] = b["line"].map({"closing": "Closing line (just before tip-off)", "opening": "Opening line (day before)"})
    base = alt.Chart(b).encode(
        x=alt.X("min_gap:O", title="Only bet when the model is at least this many points away", axis=alt.Axis(labelAngle=0, grid=False)),
        y=alt.Y("hit:Q", title=None, scale=alt.Scale(domain=[0.48, 0.64]), axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=6)),
        color=alt.Color("which:N", scale=alt.Scale(range=[ORANGE, BLUE]), legend=alt.Legend(title=None, orient="top", labelLimit=300)),
        tooltip=[alt.Tooltip("which:N", title="Against"), alt.Tooltip("min_gap:O", title="Gap at least"), alt.Tooltip("hit:Q", format=".1%", title="Hit rate"),
                 alt.Tooltip("bets:Q", format=",", title="Bets"), alt.Tooltip("roi:Q", format="+.1%", title="Return"),
                 alt.Tooltip("luck_range:Q", format=".1%", title="Luck: ±")])
    be = alt.Chart(pd.DataFrame({"y": [BREAK_EVEN], "t": ["Break-even 52.4%"]}))
    be_y = alt.Y("y:Q", title=None, scale=alt.Scale(domain=[0.48, 0.64]))
    st.altair_chart((be.mark_rule(color=INK, strokeDash=[4, 4]).encode(y=be_y) + be.mark_text(color=INK, align="left", x=4, dy=9, fontSize=11).encode(y=be_y, text="t:N")
                     + base.mark_line(strokeWidth=2) + base.mark_circle(size=80, opacity=1)).properties(height=360, title=title("How often the model's side won")), width="stretch")
    st.markdown(f"""
- **Closing lines: no edge.** By tip-off the line already includes everything this model knows, and more.
- **Opening lines: promising, not proven.** When the model was 3+ points away, the line later moved towards the model **{pct(m['line_moves_to_model'])}** of the time it moved.
  These tests assume odds of 1.91 and that you could bet the very first number, which often has low limits.
- 2024-25 opening lines are left out because that season's data is unreliable (it would have made the result look *better*).""")
    c1, c2 = st.columns(2)
    fmt = {"hit": st.column_config.NumberColumn("Hit rate", format="percent"), "roi": st.column_config.NumberColumn("Return", format="percent"),
           "bets": "Bets", "min_gap": "Gap at least", "luck_range": st.column_config.NumberColumn("Luck ±", format="percent"), "season": "Season"}
    with c1:
        st.markdown("**Opening lines, gap of 3+, by season**")
        st.dataframe(pd.DataFrame(m["opening_by_season"]), hide_index=True, width="stretch", column_config=fmt)
        st.markdown("**All bets by gap size**")
        st.dataframe(b[["line", "min_gap", "bets", "hit", "roi", "luck_range"]], hide_index=True, width="stretch", column_config={**fmt, "line": "Line"})
    with c2:
        st.markdown("**Average miss by season (closing line)**")
        st.dataframe(pd.DataFrame(m["by_season"])[["season", "games", "model_mae", "line_mae", "close_hit"]], hide_index=True, width="stretch", column_config={
            "season": "Season", "games": "Games", "model_mae": st.column_config.NumberColumn("Model", format="%.2f"),
            "line_mae": st.column_config.NumberColumn("Bookmaker", format="%.2f"), "close_hit": st.column_config.NumberColumn("Hit rate", format="percent")})
        cal = pd.DataFrame(m["winner_calibration"])
        dots = alt.Chart(cal).mark_circle(color=BLUE, size=100, opacity=1).encode(
            x=alt.X("predicted:Q", title="Model's chance the home team wins", scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=5)),
            y=alt.Y("actual:Q", title="How often it did", scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format=".0%", gridColor=GRID, tickCount=5)),
            tooltip=[alt.Tooltip("predicted:Q", format=".0%", title="Model said"), alt.Tooltip("actual:Q", format=".0%", title="Happened"), alt.Tooltip("games:Q", title="Games")])
        diag = alt.Chart(pd.DataFrame({"x": [0, 1], "y": [0, 1]})).mark_line(color=NEUTRAL, strokeDash=[4, 4]).encode(x="x:Q", y="y:Q")
        st.altair_chart((diag + dots).properties(height=300, title=title("Winner chances: on the dashed line = honest")), width="stretch")


# ---------------------------------------------------------------- teams and model

def teams():
    st.title("Teams right now")
    st.caption("Ratings are points per 100 possessions against an average team, corrected for opponents, with recent games counting more. "
               "Offence: higher is better. Defence: lower is better. Totals exclude overtime.")
    t = D["teams"].sort_values("total", ascending=False).assign(record=lambda x: x["wins"].astype(str) + "-" + (x["played"] - x["wins"]).astype(str),
                                                               hot=lambda x: x["total_l5"] - x["total"], overs=lambda x: x["overs"] * 100)
    n = st.column_config.NumberColumn
    st.dataframe(t[["team", "record", "streak", "total", "total_l5", "hot", "pts", "pts_l5", "allowed", "adj_off", "adj_def", "adj_pace", "overs", "coach"]],
                 hide_index=True, width="stretch", height=1090, column_config={
        "team": "Team", "record": "W-L", "streak": n("Streak", format="%+d"), "total": n("Game total", format="%.1f"), "total_l5": n("Total, last 5", format="%.1f"),
        "hot": n("Change", format="%+.1f", help="Last 5 minus season"), "pts": n("Scores", format="%.1f"), "pts_l5": n("Scores, last 5", format="%.1f"),
        "allowed": n("Allows", format="%.1f"), "adj_off": n("Offence", format="%+.1f"), "adj_def": n("Defence", format="%+.1f"),
        "adj_pace": n("Pace", format="%+.1f"), "overs": n("Overs", format="%.0f%%"), "coach": "Coach"})


def model():
    m = metrics
    st.title("How the model works")
    if not m:
        return
    st.caption(f"Trained {when(m['trained_at'])} on {m['train_games']:,} games to {m['data_to']}.")
    names = {"elastic_net": "ElasticNet", "xgboost": "XGBoost", "lightgbm": "LightGBM", "catboost": "CatBoost", "random_forest": "Random forest", "poisson": "Poisson",
             "blend": "Blend (used)", "ratings_only": "Ratings only", "league_average": "League average"}
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Average miss, regulation points**")
        st.dataframe(pd.DataFrame([{"Model": names[k], "miss": v["mae"], "rmse": v["rmse"], "w": f"{m['weights'][k]:.0%}" if k in m["weights"] else ""}
                                   for k, v in m["members"].items()]).sort_values("miss"), hide_index=True, width="stretch", column_config={
            "miss": st.column_config.NumberColumn("Average miss", format="%.2f"), "rmse": st.column_config.NumberColumn("RMSE", format="%.2f"),
            "w": st.column_config.TextColumn("Share of blend")})
        r = m["range_80"]
        st.markdown(f"**Is the range honest?** The 8-in-10 range held {pct(r['model'], 1)} of games. A pure Poisson range would have held only {pct(r['poisson'], 1)}: too sure of itself.")
    with c2:
        imp = D["importance"]
        if len(imp):
            g = imp.groupby("group", as_index=False)["points"].sum()
            st.altair_chart(alt.Chart(g).mark_bar(color=BLUE, cornerRadiusEnd=4, height=16).encode(
                x=alt.X("points:Q", title="Points", axis=alt.Axis(gridColor=GRID, tickCount=5)), y=alt.Y("group:N", sort="-x", title=None),
                tooltip=[alt.Tooltip("group:N", title="Group"), alt.Tooltip("points:Q", format=".2f", title="Points")]).properties(
                height=300, title=title("How much each group moves a prediction, on top of the team ratings")), width="stretch")
    if len(D["importance"]):
        with st.expander("Every feature"):
            st.dataframe(D["importance"], hide_index=True, width="stretch")


st.navigation([st.Page(tonight, title="Tonight", icon=":material/scoreboard:", default=True),
               st.Page(track, title="Track record", icon=":material/history:", url_path="track"),
               st.Page(teams, title="Teams", icon=":material/groups:", url_path="teams"),
               st.Page(backtest, title="Can it beat the bookmaker?", icon=":material/casino:", url_path="backtest"),
               st.Page(model, title="Model", icon=":material/insights:", url_path="model")]).run()
