# NBA Totals

Predicts the **total points** of every upcoming NBA game, compares it with the **bookmaker's line**, predicts the **winner**, and keeps score of every prediction against what really happened.

It is separate from `predictor/` (player points). It shares the same SQL Server database and adds its own schema, `tot`.

> **Before betting real money.** Against *closing* lines (just before tip-off) this model has **no edge**: about 51% of its picks won over 8,000+ games, and you need 52.4% to break even. Against *opening* lines (the day before) it did better, about 56% on gaps of 3+ points, but that is a test on past data with assumptions listed [below](#can-it-beat-the-bookmaker). Watch the **Track record** page for 300+ picks before trusting it.

## Every day

```powershell
# 1. The usual pipeline, so last night's games are in the database
.venv\Scripts\python.exe src\run_job.py schedule
.venv\Scripts\python.exe src\run_job.py game_logs
.venv\Scripts\python.exe src\run_job.py team_logs
.venv\Scripts\python.exe src\run_job.py team_scoring

# 2. Load results, lines and injuries, grade yesterday's picks, predict today and tomorrow (1-2 minutes)
.venv\Scripts\python.exe totals\run.py daily

# 3. Open the app: http://localhost:8502
.venv\Scripts\streamlit run totals\app.py --server.port 8502
```

**Optional, not switched on:** `scripts\register_totals_task.ps1` makes Windows do steps 1 and 2 every day at 7pm.

Once a week, `totals\run.py train` re-tests and retrains everything (about 10 minutes).

**When to run it:** any edge is in early lines, so run `daily` as soon as the next day's lines are up. Run it again closer to tip-off for late injury news. The last run before tip-off is the one that's graded; every run is kept in `tot.prediction_log`.

## How a total is predicted

1. **Remove overtime.** Overtime adds about 22 points by luck. The model learns from the score after four quarters, and adds overtime back at the end as a chance (about 5%), because a bookmaker's total counts it.
2. **Rate every team.** Offence, defence and pace, corrected for who they played and where, recent games counting more. Two teams' ratings give a first expected total.
3. **Adjust it.** Six models each predict how far the game will land from that number, using about 200 features:

| Group | What's in it |
|---|---|
| Form | Last 3, 5, 10 games, weighted average and season: points for and against, shooting, pace, free throws, rebounds, turnovers. Hot or cold (last 5 against season), winning and losing streaks |
| Players | Who is available, their usual scoring, efficiency, pace and defence; points and minutes missing; how tonight's line-up differs from the last 10 games |
| Matchup | One team's offence with the other's defence: threes, paint, fast breaks, second chances, free throws |
| Schedule | Rest, back-to-backs, 3 games in 4 nights, travel, time zones, altitude, weekday or weekend, local tip-off time, playoffs, NBA Cup |
| Coaches | How fast and high-scoring each coach's teams have been, and how long he's been there |
| Referees | How their games usually go (announced about 1am Sydney time on game day) |
| History | Meetings between the two teams, and the playoff series so far |
| League | Is the whole league scoring more or less than usual right now? |

4. **Blend them.** Weights come from games the models hadn't seen.
5. **Turn it into a chance.** Misses follow a bell curve with a spread of about 17.5 points. A pure Poisson model assumes 15 and is overconfident: its 8-in-10 range held only 73% of games.

**Honest chance** in the app starts from the bookmaker's line and moves only about a seventh of the way to the model, because that's how much of a gap has turned out to be real against closing lines.

## How well it works

Tested by standing at the start of each half-season, training only on earlier games, and predicting the next half (2020-21 to now, 8,194 games). Exact current numbers are in the app.

| | Average miss (regulation points) |
|---|---|
| **Blend (used)** | **13.94** |
| ElasticNet | 13.95 |
| XGBoost | 13.98 |
| CatBoost | 13.99 |
| LightGBM, random forest | 14.00 |
| Poisson | 14.03 |
| Team ratings only | 14.32 |
| League average | 15.38 |

The models are close because a single game is mostly luck: even the bookmaker misses by 14.2 points on average.

**Winners:** 66.3% right (bookmaker's favourite: 67.7%).

### Can it beat the bookmaker?

| Bet when the model is this far from the line | Closing line | Opening line |
|---|---|---|
| Any gap | 50.6% | 52.5% |
| 2+ points | 51.5% | 55.8% |
| **3+ points** | **51.1%** (2,873 bets) | **56.0%** (1,189 bets) |
| 5+ points | 51.0% | 59.9% |

What to keep in mind about the opening-line column:

- **Hindsight was removed.** For past games the model knows who really played, which makes it look like it hits 60% against opening lines. The numbers above only use who missed the *previous* game.
- It assumes odds of 1.91 and that you could bet the very first number. Real opening bets have low limits, and the line may move first.
- Only three seasons have usable opening lines. 2024-25 is left out: 9% of that season's lines "moved" 8+ points, which looks like bad data.
- The lines are DraftKings (US). Your bookmaker's number may differ, so type it into **check your own line**.

## The app

| Page | What it shows |
|---|---|
| **Tonight** | Each game: predicted score, winner, model total, line, gap, who's out, why, and a checker for your own line and odds |
| **Track record** | Every prediction made before tip-off next to the result, hit rate, profit, and whether the line moved our way |
| **Teams** | Ratings, pace, streaks, scoring now against the season, overs, coach |
| **Can it beat the bookmaker?** | The past-season test |
| **Model** | Each model's accuracy and what drives predictions |

Gap sizes: **Big gap** = 3+ points from the line, **Small gap** = 1.5 to 3, **Pass** = less.

## Files

| File | What it does |
|---|---|
| `load.py` | Fetches what the database lacks: quarter scores, lines, referees and injuries (ESPN), every player's box score (NBA.com) |
| `features.py` | One row per game, everything known before tip-off |
| `models.py` | The models, the blend, and the points spread |
| `train.py` | The season-by-season test, then final training |
| `predict.py` | Predicts, saves to SQL, grades |
| `app.py`, `run.py`, `db.py` | The app, the command line, the database access |
| `coaches.csv` | Head coaches with start dates. **Add a line when a team changes coach** |
| `../sql/05_totals.sql` | The `tot` tables |

`dbo.player_game_log` only holds players still active today (in 2017-18, about 40 of each team's 106 points), so this project keeps its own complete copy in `tot.player_game`.

## Limitations

- **ESPN's feeds are free but unofficial.** If they change, lines and injuries stop until `load.py` is updated.
- **Late scratches** after the last run aren't known. "Day-to-day" players count as 50% likely to play.
- Rookies and players back from long absences have little data behind them.
- The coach list was built by hand; early-summer start dates are approximate, which doesn't affect any game.
