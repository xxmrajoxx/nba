# NBA Predictor

Finds the NBA players most likely to **score fewer points than expected** in their next game, and shows why.

For every rotation player in the upcoming games it predicts:

- **A. Expected points**, from a stacking ensemble of five models (XGBoost, LightGBM, CatBoost, random forest, ElasticNet)
- **B. Expected shortfall**: how far under his usual (season average) the model expects him to be
- **C. The chance of going under**: under his usual, under 80% of it, or **under any bookmaker line** you type in

and ranks everyone by how likely they are to under-perform. It also predicts each team's score, shots, rebounds, pace and chance of winning, and looks for **patterns** across every game since 2017-18 (losing team, strong defence...).

> **About betting.** Bookmakers' lines already price in most of what this model knows, plus tonight's injury news, which it doesn't have. The model is honest about its chances (see *How well it works*), but whether it beats real lines is only shown by the **Track record** page: save your lines in **My lines** and let it grade them for a few weeks before trusting any "value".

## Contents

1. [Running it](#running-it)
2. [How it fits together](#how-it-fits-together)
3. [The data](#the-data)
4. [The features](#the-features)
5. [The models](#the-models)
6. [How well it works](#how-well-it-works)
7. [What the patterns say](#what-the-patterns-say)
8. [Limitations](#limitations)
9. [Ideas for next steps](#ideas-for-next-steps)

---

## Running it

From the project folder, with SQL Server running:

```powershell
# 1. Load last night's games (the usual daily pipeline), plus the new team scoring job
.venv\Scripts\python.exe src\run_job.py players
.venv\Scripts\python.exe src\run_job.py schedule
.venv\Scripts\python.exe src\run_job.py game_logs
.venv\Scripts\python.exe src\run_job.py usage
.venv\Scripts\python.exe src\run_job.py team_logs
.venv\Scripts\python.exe src\run_job.py team_scoring

# 2. Retrain, find patterns and predict the next 3 days (about 22 minutes; `predict` alone is about 1 minute)
.venv\Scripts\python.exe predictor\run.py all

# 3. Open the app at http://localhost:8501
.venv\Scripts\streamlit run predictor\app.py
```

Other commands:

| Command | What it does | Time |
|---|---|---|
| `predictor\run.py train` | Train and test every model, save them to `predictor/models/` | ~15 min (the random forests are most of it) |
| `predictor\run.py predict` | Predict with the saved models (no retraining) | ~30 s |
| `predictor\run.py predict --date 2026-12-25 --days 1` | Predict one specific US date | ~30 s |
| `predictor\run.py patterns` | Rebuild the pattern tables | ~1 min |

In the app, **Update predictions** (sidebar) re-runs `predict` after you mark players out.

Retraining every day isn't required: `predict` alone uses the newest games for the *features* (form, averages, streaks). Retrain weekly or so, so the models also *learn* from them.

Needs `xgboost`, `lightgbm`, `catboost` and `scikit-learn` (all in `requirements.txt`). The first `predict` creates the `pred` schema in SQL Server.

---

## How it fits together

```
SQL Server (loaded by src/)  ──▶  data.py           read team games, player games, schedule, rosters
                                  features.py       everything known going into each game (no peeking)
                                  player_models.py  the points ensemble, its spread, the under-performance ensemble
                                  train.py          fit + test every model against simple rules → models/
                                  patterns.py       under-performance rates by situation → outputs/
                                  predict.py        upcoming games → outputs/*.parquet and SQL (schema pred)
                                  app.py            Streamlit, reads outputs/ only
```

| File | What it does |
|---|---|
| `data.py` | The only file that talks to SQL Server. Reads `dbo`, writes only to `pred` |
| `features.py` | Builds the model inputs in eight groups. Upcoming games go through the same code as past ones |
| `player_models.py` | XGBoost, LightGBM, CatBoost, random forest, ElasticNet, the stacking blend, quantile regression, the spread model and the points grid |
| `train.py` | Time-based train/valid/test split, fits every model, writes `outputs/metrics.json` |
| `predict.py` | Team then player predictions, ranking, warning signs, the model's own reasons; saves to SQL |
| `patterns.py` | Groups past games by situation and counts under-performances |
| `labels.py` | Turns column names like `o_l10_def_rating` into "opponent defensive rating (last 10)" |
| `app.py` | Six pages in two groups: **Tonight** (Slate, Rankings, My lines) and **Research** (Players, Track record, Model) |
| `run.py` | The command line |
| `../sql/04_predictor.sql` | The `pred` tables and views (created automatically on the first run) |

The app never touches the database: `predict.py` writes everything it needs to `outputs/`, including each player's full points distribution (`player_grid.parquet`), so the app can price any line instantly.

---

## The data

All from the existing `nba` database (2017-18 to today). All active players are included, with every game they have played since 2017-18:

| Table | Used for |
|---|---|
| `dbo.team_game_log` | Team box scores and advanced stats (ratings, pace, eFG%, rebound %, steals, blocks) |
| `dbo.team_game_scoring` | Second-chance, paint, fast-break points and points off turnovers, for and against, plus the shot mix |
| `dbo.player_game_log` + `dbo.player_game_usage` | Player box scores, advanced stats and share-of-team stats |
| `dbo.schedule` | Upcoming games and tip-off times |
| `dbo.player` | Each active player's current team and position |

### What it writes (schema `pred`)

Grain of every player table: **game_id + player_id + opponent_team_id**.

| Table / view | What's in it |
|---|---|
| `pred.player_game_features` | The features behind each prediction, grouped: form, opponent defence, team, environment, head-to-head, availability, defensive matchup, scoring suppression |
| `pred.player_prediction` | Expected points, expected shortfall, 10th-90th percentile range, chance under his usual, chance under 80% of it, risk, daily rank |
| `pred.team_prediction` | Each team's predicted score, margin, pace and chance of winning |
| `pred.bet_line` | Lines saved from the app's **My lines** page, with the odds and the model's chance at the time |
| `pred.v_player_prediction_result` | Every prediction next to what happened (feeds the **Track record** page) |
| `pred.v_underperformance_ranking` | Each day's ranking |
| `pred.v_bet_result` | Your saved lines graded: won, lost, push, void, profit at the odds you entered |

Rolling features are rebuilt from the source tables on every run rather than stored for every past game: one code path means training and tonight's predictions can't drift apart. `pred.player_game_features` keeps what each prediction actually used.

---

## The features

**The one rule:** a game's features only use games *before* it. Every average is shifted by one game, so the model never sees the result it's predicting. Using it by accident is called *leakage*, and it makes a model look brilliant in testing and useless in real life.

For each **team**, going into the game, and the same for its **opponent**: form over the last 3 and 10 games and the season (points, shots by type, rebounds, ratings, pace, steals, blocks, second-chance and paint points, win rate), what its defence allows, streak, rest, back-to-back, and matchup gaps (my offence minus your defence, net rating gap, rest advantage).

For each **player**, 158 features in eight groups:

| Group | Features |
|---|---|
| **Player form** | last 3, 5, 10, 20 games, season and last season: points, minutes, shots, free throws, FG/3P/FT%, usage, true shooting, share of team points. A *weighted* average (recent games count more: a game 5 games ago counts half). Trends, and how much his scoring swings |
| **Opponent defence** | defensive rating, points allowed, eFG% allowed, 3s and free throws allowed, steals, blocks, pace |
| **Team performance** | offensive and net rating, win rate, streak |
| **Game environment** | home/away, rest days, back-to-back (both teams), how lopsided the game looks (blowouts sit starters) |
| **Head-to-head** | his games against this opponent since 2017-18: points, and points *relative to his usual at the time* |
| **Player availability** | teammates out tonight and the points, shots and minutes they usually take with them (split into *newly* out, which form can't know yet), opponents out, team games he missed, minutes last 3 vs last 20 (rotation changes) |
| **Defensive matchup** | how this defence has treated players of his position (guards, forwards, centers): their points as a share of their usual, last 10 games and season |
| **Scoring suppression** | how far below or above their usual all scorers have been against this defence, and his own recent gap between actual and usual |

Matchup and suppression are measured *relative to each scorer's own average*, so they don't depend on how many players the database holds for older seasons. There's no starting-lineup data, so starters and rotation changes come from minutes.

**Upcoming games are just rows with no result yet**, appended before the averages are computed. So tonight's features come out of exactly the same code the models were trained on.

---

## The models

### A. Expected points: a stacking ensemble

| Model | What it is |
|---|---|
| **XGBoost** | Gradient-boosted trees: hundreds of small trees, each correcting the previous ones' mistakes |
| **LightGBM** | The same idea, grown leaf by leaf: faster, finds different splits |
| **CatBoost** | Boosted trees that also use the player, team and opponent *as categories*, learning in time order so it never peeks |
| **Random forest** | Hundreds of independent deep trees, averaged |
| **ElasticNet** | A straight-line model with a penalty on big weights: the statistical baseline |
| **Stacking blend** | Non-negative weights for the five, learned on a season none of them trained on |

### B and C. Shortfall and the chance of going under any line

Expected points alone can't say how likely 18.5 is. So the model also predicts the **spread** for this player tonight (a streaky 3-point shooter swings more than a center), scales the distribution of its own past misses by it, and averages that with **quantile regression** (LightGBM models of the 10th, 25th, 50th, 75th and 90th percentile, the "bad night" and "good night"). The result is a **points grid**: the chance he scores under 0.5, 1.5, ... 70.5. Every number shown comes from it: the chance under his usual, under 80% of it, under your bookmaker's line, and the range.

**Expected shortfall** = his usual minus expected points (positive = expected to fall short).

### Under 80% of his usual

XGBoost and LightGBM **classifiers** answer "will he score under 80% of his season average?" directly. A logistic regression combines them with the grid's answer. Only players who usually score 5+ are judged. The reasons in the app come from SHAP values: how much each feature pushed this prediction up or down.

### Testing by time, never at random

Learn from 2017-18 to 2023-24. Use 2024-25 to decide when to stop adding trees (*early stopping*), to learn the stacking weights, and to fit the spread. Then score once on 2025-26 and this season. A random split would let the model learn from games played *after* the ones it's tested on. After testing, the models are refitted on every season, so predictions use the latest games too.

**Who wins:** XGBoost on the team features. Each game is predicted from both sides and the two are averaged, so the chances add up to 100%.

---

## How well it works

Filled in from `outputs/metrics.json` (the **Model** page in the app always shows the latest). Trained 26 Dec 2026 on games to 25 Dec. Tested on 2025-26 and this season: **36,340 player games the models never saw**.

**A. Expected points: average miss (MAE), RMSE and R²** (players average 10.8 points)

| Model | MAE | RMSE | R² | Share of the blend |
|---|---|---|---|---|
| **Stacked ensemble** | **4.51** | **5.87** | **0.543** | |
| CatBoost | 4.54 | 5.89 | 0.539 | 49% |
| XGBoost | 4.56 | 5.89 | 0.539 | 10% |
| LightGBM | 4.57 | 5.90 | 0.538 | 21% |
| ElasticNet | 4.60 | 5.94 | 0.532 | 19% |
| Random forest | 4.61 | 5.93 | 0.534 | 3% |
| Weighted recent average | 4.74 | 6.17 | 0.495 | |
| Season average | 4.76 | 6.25 | 0.482 | |
| Last 5 average | 4.93 | 6.45 | 0.449 | |
| *v1 (XGBoost only, fewer features)* | *4.60* | | | |

The blend beats every single model, and the new features plus the ensemble take the miss from 4.60 (v1) to 4.51 points. That's about 5% better than "he'll score his season average". CatBoost earns the biggest share because it can learn each player, team and opponent as a category.

**C. Chance of going under: are the percentages honest?**

| Model said (under 80% of usual) | Player games | Actually happened |
|---|---|---|
| under 20% | 1,730 | 17% |
| 20-30% | 6,974 | 27% |
| 30-40% | 8,802 | 36% |
| 40-50% | 6,387 | 45% |
| 50-60% | 2,990 | 52% |
| 60-70% | 1,138 | 67% |
| 70%+ | 583 | **80%** |

| Under 80% of usual | ROC AUC | PR AUC | Log loss | Brier |
|---|---|---|---|---|
| Combined (production) | **0.647** | **0.543** | **0.632** | **0.221** |
| XGBoost classifier | 0.642 | 0.539 | 0.635 | 0.222 |
| From the points distribution | 0.646 | 0.542 | 0.632 | 0.221 |
| Base rate, no model (38.5%) | 0.500 | 0.386 | 0.670 | 0.238 |

The points distribution alone is as good as the dedicated classifiers, which is why the same grid can be trusted for any line. The 10th-90th percentile range holds 83% of games (aim: 80%).

**Does the ranking work?** Each test day, the 10 players ranked most likely to go under (among scorers who usually get 8+):

| Top picks each day (270 days) | Hit rate | Everyone |
|---|---|---|
| Top 10: under 80% of usual | **55%** | 37% |
| Top 10: under a typical line | **67%** | 54% |
| Top 3: under a typical line | **71%** | 54% |

A "typical line" is a stand-in for a bookmaker's: half his season average plus half his last 10, rounded to x.5. **Real lines are sharper**: they know tonight's injury news and the lines move with the money. So real hit rates against real lines will be lower than this, and only the **Track record** page can say by how much. On typical lines the model's chances run 2-3 points *low* (it says 46%, it happens 48%), so it's slightly cautious about unders, not over-confident.

**What drives it** (share of what the points model learned): player form 93%, availability (teammates out, missed games, rotation) 2.5%, opponent defence 1.6%, then environment, team, suppression, head-to-head and matchup at under 1% each. For *under-performance* the non-form groups matter more (a third of the signal). Form tells you his level; the matchup and availability features shift the odds of a bad night.

**Teams** (unchanged): picks the winner 67.0% of the time (AUC 0.732; "better net rating wins" gets 65.3%); team points MAE 9.6 vs 10.4 for season average.

---

## What the patterns say

From 116,150 past games of players who usually score 5+ (overall under-performance rate 35.4%):

| Situation | Under-performs | vs overall |
|---|---|---|
| His minutes down 3+ (last 5 vs season) | 48% | much more often |
| Coming off the bench (<20 min) | 47% | much more often |
| Cold: last 5 games 3+ points under his average | 43% | more often |
| Opponent in the top third for defence | 38% | a little more often |
| Opponent in the bottom third for defence | 33% | less often |
| **His team is losing (4 or fewer wins in last 10)** | **34%** | **slightly *less* often** |
| His team is winning (6+ of last 10) | 37% | slightly more often |
| Starter (28+ min) | 31% | less often |

The surprise: **players on losing teams don't under-perform more**. Losing teams lean harder on their scorers and rarely rest them in blowouts; winning teams spread the load and sit starters in the fourth quarter. A strong opposing defence does matter, but less than the player's own minutes and form. The worst combination of team form and defence is a *winning* team against a *strong* defence (39%).

---

## Limitations

- **No injury report.** The NBA API has none. A player who missed his team's last 2+ games is treated as out (and his teammates get his shots); anyone else is assumed to play. Mark late scratches in the sidebar's **Who's out** box and press **Update predictions**. Minutes limits are still invisible.
- **No starting lineups.** Role and rotation changes come from minutes, so a surprise promotion to the starting five only shows after a game or two.
- **Only today's players.** `dbo.player_game_log` holds the players currently in `dbo.player`, so older seasons are mostly players who stayed in the league. Matchup and suppression features are measured relative to each player's own average to stay fair across seasons, and training from 2020 or 2022 instead of 2017 gave the same accuracy.
- **Points are noisy.** R² of 0.54 means about half of the game-to-game swing is predictable. The value is in the *ranking* and in honest probabilities, not exact numbers.
- **Predictions 2-3 days out** use form as of today (each date is built separately, so nothing in between is guessed). Re-run on the day.
- **Beating a bookmaker is a different test** from beating a season average. See the note at the top.

---

## Ideas for next steps

1. **Injury feed:** an official injury report (the NBA publishes PDFs) to fill **Who's out** automatically.
2. **Calibrate against real lines:** once **Track record** has a few hundred graded lines, check how the model's chance compares with the bookmaker's implied chance, and recalibrate if needed.
3. **Starting lineups:** a source for confirmed starters an hour before tip-off.
4. **Tracking stats** (touches, drives) once the tracking backfill for 2017-25 is done.
5. **Other markets:** the same grid approach works for rebounds, assists and threes.
6. **Hyperparameter tuning** with time-series cross-validation (`sklearn.model_selection.TimeSeriesSplit`).
