# Data loads: what's in the database, and what to run next

A record of which data has been loaded into the `nba` database, what is missing, and the commands to run next. **Update the "Last checked" date, the coverage tables and the load log after every load.** The [coverage queries](#check-coverage-yourself) at the bottom produce every number on this page.

**Last checked: 24 December 2026, 21:25 (Sydney time).**

## Contents

1. [At a glance](#at-a-glance)
2. [Coverage by season](#coverage-by-season)
3. [Gaps and pending work](#gaps-and-pending-work)
4. [Views, the app snapshot and the models](#views-the-app-snapshot-and-the-models)
5. [Load log](#load-log)
6. [What to run next](#what-to-run-next)
7. [Check coverage yourself](#check-coverage-yourself)

---

## At a glance

| Table | Loaded | Last loaded |
|---|---|---|
| `dbo.team` | All 30 teams | 11 Oct 2026 |
| `dbo.player` | 628 players, 527 active, all with birthdates | 24 Dec 2026 |
| `dbo.schedule` | 2017-18 to 2025-26, and 2026-27 (full season schedule) | 24 Dec 2026 |
| `dbo.player_game_log` | 2017-18 to 2025-26 (regular season + playoffs), 2026-27 to **23 Dec 2026** (US date) | 24 Dec 2026 |
| `dbo.player_game_usage` | Same as the game log (one row per game-log row) | 24 Dec 2026 |
| `dbo.team_game_log` | Same seasons as the game log | 24 Dec 2026 |
| `dbo.team_game_scoring` | **New.** Same as the team game log (one row per team-log row): second-chance, paint, fast-break points and shot mix, for the predictor | 24 Dec 2026 |
| `dbo.player_game_tracking` | 2025-26 complete; 2026-27 to 23 Dec 2026 (23 Dec pending); 3 test dates in 2017-18 | 24 Dec 2026 |

**Missing entirely:** preseason games (any season), and tracking for 2017-18 to 2024-25.

Times in `etl.job_run` are UTC, 11 hours behind Sydney (AEDT): a job finishing at 21:15 Sydney time shows as 10:15.

**Dates are US dates.** The NBA schedule dates games by US time, so "last night's games" in Sydney are the previous US date's games.

---

## Coverage by season

### Game logs

| Season | Regular season | Playoffs | First game | Last game |
|---|---|---|---|---|
| 2017-18 | 6,644 rows, 1,230 games | 516 rows, 82 games | 17 Oct 2017 | 8 Jun 2018 |
| 2018-19 | 8,425 rows, 1,230 games | 596 rows, 82 games | 16 Oct 2018 | 13 Jun 2019 |
| 2019-20 | 8,741 rows, 1,059 games | 690 rows, 83 games | 22 Oct 2019 | 11 Oct 2020 |
| 2020-21 | 10,403 rows, 1,080 games | 916 rows, 85 games | 22 Dec 2020 | 20 Jul 2021 |
| 2021-22 | 13,521 rows, 1,230 games | 1,182 rows, 87 games | 19 Oct 2021 | 16 Jun 2022 |
| 2022-23 | 16,370 rows, 1,230 games | 1,248 rows, 84 games | 18 Oct 2022 | 12 Jun 2023 |
| 2023-24 | 19,014 rows, 1,230 games | 1,357 rows, 82 games | 24 Oct 2023 | 17 Jun 2024 |
| 2024-25 | 21,545 rows, 1,230 games | 1,682 rows, 84 games | 22 Oct 2024 | 22 Jun 2025 |
| 2025-26 | 24,502 rows, 1,230 games | 1,836 rows, 85 games | 21 Oct 2025 | 13 Jun 2026 |
| 2026-27 | 9,956 rows, 452 games | (not started) | 20 Oct 2026 | **23 Dec 2026** |

Rows are player-games for **players in `dbo.player`** (today's active players plus anyone previously loaded), not every player in the league. Older seasons therefore have fewer rows: only the players still around today. 2019-20 and 2020-21 have fewer games because of COVID-shortened seasons.

### The other tables, per season

| Season | Game log rows | Usage rows | Team rows | Schedule rows | Tracking rows | Tracking dates done |
|---|---|---|---|---|---|---|
| 2017-18 | 7,160 | 7,160 | 2,624 | 1,393 | 90 | 3 of 212 |
| 2018-19 | 9,021 | 9,021 | 2,624 | 1,395 | 0 | 0 of 213 |
| 2019-20 | 9,431 | 9,431 | 2,284 | 1,145 | 0 | 0 of 192 |
| 2020-21 | 11,319 | 11,319 | 2,330 | 1,221 | 0 | 0 of 187 |
| 2021-22 | 14,703 | 14,703 | 2,634 | 1,393 | 0 | 0 of 210 |
| 2022-23 | 17,618 | 17,618 | 2,628 | 1,394 | 0 | 0 of 209 |
| 2023-24 | 20,371 | 20,371 | 2,624 | 1,396 | 0 | 0 of 204 |
| 2024-25 | 23,227 | 23,227 | 2,628 | 1,400 | 0 | 0 of 210 |
| 2025-26 | 26,338 | 26,338 | 2,630 | 1,400 | 26,338 | 208 of 208 |
| 2026-27 | 9,956 | 9,956 | 904 | 1,298 (whole season) | 9,956 | 60 of 61 |

Usage rows should always equal game log rows. Team rows are 2 per game across all teams, so they don't depend on `dbo.player`.

### Tracking dates done (`etl.date_load`)

| Date | Rows | Note |
|---|---|---|
| 17 Oct 2017 | 13 | Test date |
| 18 Oct 2017 | 57 | Test date |
| 19 Oct 2017 | 20 | Test date |
| 2025-26 season | 26,338 | All 208 dates, loaded 27 Oct 2026 |
| 20 Oct 2026 | 68 | |
| 21 Oct 2026 | 254 | |
| 22 Oct 2026 | 45 | |
| 23 Oct 2026 | 275 | Loaded 26 Oct, once the NBA had published them |
| 24 Oct 2026 | 170 | Loaded 26 Oct |
| 25 Oct 2026 | 157 | Loaded 27 Oct |
| 26 Oct 2026 | 212 | Loaded 28 Oct |
| 27 Oct 2026 | 94 | Loaded 29 Oct |
| 28 Oct 2026 | 256 | Loaded 30 Oct |
| 29 Oct 2026 | 66 | Loaded 11 Nov |
| 30 Oct to 9 Nov 2026 | 1,882 | 10 dates (no games on 3 Nov), all loaded 11 Nov: 232, 161, 89, 334, 316, 52, 200, 152, 161, 185 |
| 10 Nov 2026 | 141 | Loaded 30 Nov |
| 11 to 28 Nov 2026 | 2,753 | 17 dates (no games on 26 Nov, Thanksgiving), all loaded 30 Nov: 223, 90, 193, 107, 199, 186, 103, 279, 89, 181, 126, 149, 227, 70, 191, 233, 107 |
| 29 Nov 2026 | 208 | Loaded 3 Dec |
| 30 Nov 2026 | 148 | Loaded 3 Dec |
| 1 Dec 2026 | 159 | Loaded 3 Dec |
| 2 Dec 2026 | 229 | Loaded 5 Dec |
| 3 Dec 2026 | 65 | Loaded 5 Dec |
| 4 Dec 2026 | 38 | Loaded 7 Dec |
| 5 Dec 2026 | 49 | Loaded 7 Dec |
| 6 Dec 2026 | 154 | Loaded 24 Dec |
| 7 to 22 Dec 2026 | 2,190 | 14 dates (no games on 9 and 11 Dec), all loaded 24 Dec: 93, 42, 286, 177, 129, 244, 42, 302, 60, 250, 79, 205, 220, 61 |
| 23 Dec 2026 | (pending) | Not published yet |

---

## Gaps and pending work

In priority order.

| Gap | Why it matters | Command | Time |
|---|---|---|---|
| **Tracking for 23 Dec 2026** | Distance, passing and touches missing until the NBA publishes them (a day or two after the games) | `run_job.py tracking --season 2026-27` (retries automatically) | Under a minute |
| **Tracking 2017-18 to 2024-25** | More games for the tracking stats in the models (they currently rest on 2025-26 and 2026-27 only) | `run_job.py tracking` | About 3.5 hours, resumable |
| **Preseason** | October birthdays (e.g. Josh Giddey, 10 Oct) only ever fall in the preseason | Needs a code change: add `"Pre Season"` to `SEASON_TYPES` in `src/config.py` | |
| **2016-17 and earlier** | Optional. Only a few players still active | `game_logs --backfill`, etc. | |

---

## Views, the app snapshot and the models

**Views are never "loaded".** They are saved queries that read the tables every time, so they are always as current as the tables underneath. Nothing needs running for them. The SQL defines them; `init_db` (re)creates them after the SQL files change.

| View | Built from | Current as of |
|---|---|---|
| `v_player_game_birthday` | player_game_log + player | the tables |
| `v_birthday_week_vs_season` | v_player_game_birthday | the tables |
| `v_upcoming_birthday_week_games` | schedule + player (games from today on) | the tables |
| `v_team_game_context`, `v_team_key_players`, `v_team_game_absences` | team_game_log + player_game_log | the tables |
| `v_player_missed_games` | team_game_log + player_game_log | the tables |
| `v_player_game_context` | all of the above + schedule | the tables |
| `v_player_game_features` | everything: the modelling view | the tables |

**Two things are copies and do need refreshing** after a load:

| Copy | Last refreshed | Covers | Refresh with |
|---|---|---|---|
| Parquet snapshot for the app (`data/`) | 7 Dec 2026, 22:00 | Tables as of then (to 6 Dec 2026), 11 files including usage and tracking for the Game logs page | `run_job.py export` |
| Model results (`outputs/`) | 7 Dec 2026, 22:01 | 136,580 regular-season games, 573 players, 2017-18 to 2026-27; 15 stats including tracking | `src\models\run_models.py` |

The exact times are in `data/manifest.json` and `outputs/model_info.json`.

---

## Load log

Newest first. Add a row for every load.

| Date (Sydney) | What was run | Result |
|---|---|---|
| 24 Dec 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; **new** `team_scoring --loaded` (all 10 seasons); then `export` and `run_models.py`; then `predictor\run.py all` | Caught up 17 days (last load 7 Dec): 7 to 23 Dec (US dates), 116 games, 2,533 player rows. Season total 452 games, 9,956 player rows, none of the played games missing. Tracking for 6 to 22 Dec completed (15 dates); 23 Dec pending. New table `dbo.team_game_scoring`: 23,910 rows, matching `dbo.team_game_log`. Players unchanged at 628, active 526 to 527. No failed jobs. Birthday models: 0 of 45 estimates significant. Predictor trained and predicted 13 games (25-27 Dec) |
| 7 Dec 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Caught up 2 days (last load 5 Dec): 5 and 6 Dec (US dates), 9 games, 203 player rows. Season total 336 games, 7,423 player rows, none of the played games missing. Tracking for 4 and 5 Dec completed (2 dates, 87 rows); 6 Dec pending. Players unchanged at 628 (all with birthdates), active 527 to 526. 2026-27 schedule rows 1,297 to 1,298. No failed jobs. Models: 0 of 45 estimates significant |
| 5 Dec 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Caught up 2 days (last load 3 Dec): 3 and 4 Dec (US dates), 5 games, 103 player rows. Season total 327 games, 7,220 player rows, none of the played games missing. Tracking for 2 and 3 Dec completed (2 dates, 294 rows); 4 Dec pending. Players unchanged at 628 (all with birthdates), 527 active. 2026-27 schedule rows 1,296 to 1,297. No failed jobs. Models: 0 of 45 estimates significant |
| 3 Dec 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Caught up 3 days (last load 30 Nov): 30 Nov to 2 Dec (US dates), 26 games, 536 player rows. Season total 322 games, 7,117 player rows, none of the played games missing. Tracking for 29 Nov to 1 Dec completed (3 dates, 515 rows); 2 Dec pending. Players 627 to 628 (all with birthdates), still 527 active. No failed jobs. Models: 0 of 45 estimates significant |
| 30 Nov 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Caught up 19 days (last load 11 Nov): 11 to 29 Nov (US dates), 136 games, 2,961 player rows. Season total 296 games, 6,581 player rows, none of the played games missing. No games on 26 Nov (Thanksgiving). Tracking for 10 to 28 Nov completed (18 dates, 2,894 rows); 29 Nov pending. Players 624 to 627 (all with birthdates), active 521 to 527. 2026-27 schedule rows 1,274 to 1,296. No failed jobs. Models: 0 of 45 estimates significant |
| 11 Nov 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Caught up 12 days in one run (last load 30 Oct): 30 Oct to 10 Nov (US dates), 89 games, 2,023 player rows. Season total 160 games, 3,620 player rows, none of the played games missing. No games on 3 Nov. Tracking for 29 Oct to 9 Nov completed (11 dates); 10 Nov pending. Players 623 to 624 (all with birthdates), active 523 to 521. No failed jobs. Models: 0 of 45 estimates significant |
| 30 Oct 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Loaded 29 Oct (US date): 3 games, 66 player rows. Season total 71 games, 1,597 player rows, none of the played games missing. Tracking for 28 Oct completed; 29 Oct pending. Active players 522 to 523. The NBA has fixed the Booker duplicate (0022600124): no rows dropped. No failed jobs. Models: 0 of 45 estimates significant |
| 29 Oct 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Loaded 28 Oct (US date): 12 games, 256 player rows. Season total 68 games, 1,531 player rows, none of the played games missing. Tracking for 27 Oct completed; 28 Oct pending. Players 622 to 623 (all with birthdates), 522 active. Booker duplicate (0022600124) dropped again. No failed jobs. Models: 0 of 45 estimates significant |
| 28 Oct 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Loaded 27 Oct (US date): 4 games, 94 player rows. Season total 56 games, 1,275 player rows, none of the played games missing. Tracking for 26 Oct completed; 27 Oct pending. Active players 521 to 522. Booker duplicate (0022600124) still in the NBA data and dropped again. `etl.job_run` ids jumped from 63 to 1063 (SQL Server identity gap after a restart; no runs missing). Models: 0 of 45 estimates significant |
| 27 Oct 2026 | Daily jobs for 2026-27; `game_logs`, `usage`, `team_logs`, `schedule`, `tracking`, all `--season 2025-26`; then `export` and `run_models.py` | Loaded 26 Oct (US date): 9 games, 212 player rows; 2026-27 now 52 games, 1,181 rows. **2025-26 loaded**: 26,338 player rows (1,315 games incl. playoffs), tracking for all 208 dates (~27 min). Tracking for 25 Oct completed; 26 Oct pending. First `game_logs` run failed: the NBA lists Devin Booker twice in 0022600124 (PHX @ OKC, 26 Oct), the extra row for OKC with 0 min; `player_game_logs.py` now drops such duplicates, keeping the row with most minutes. Models now include tracking stats (15 stats): 0 of 45 estimates significant |
| 26 Oct 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | Loaded 25 Oct (US date): 7 games, 157 player rows. Season total 43 games, 969 player rows, none of the 43 played games missing. Tracking for 23-24 Oct completed (published since); 25 Oct pending. Active players 519 to 521. Models: still no significant birthday effect |
| 25 Oct 2026 | `players`, `schedule`, `game_logs`, `usage`, `team_logs`, `tracking`, all `--season 2026-27`; then `export` and `run_models.py` | 2026-27 opening week loaded: 36 games, 812 player rows (20-24 Oct). Active players 622 → 519 after roster cuts. Tracking for 23-24 Oct not published yet; fixed the tracking job so those dates retry |
| 18 Oct 2026 | `schedule --loaded`; `tracking --limit 3` (after adding passing, touches and starters) | Past schedules for 2017-18 to 2024-25 (10,737 games). Tracking re-tested on 3 dates |
| 11-14 Oct 2026 | `game_logs` for 2017-18 to 2024-25 (reloaded by hand), `usage --loaded`, `team_logs --loaded` | 8 seasons of game logs (112,850 rows), usage and team logs to match |
| 11 Oct 2026 | `init_db`, `teams`, `players`, `schedule` (2026-27), `tracking --limit 3` | Database created. 30 teams, 622 players with birthdates, the 2026-27 schedule. Tracking tested on 3 dates |

---

## What to run next

All commands run from the project folder: `C:\Users\andre\PycharmProjects\ajo\nba`.

### During the season (daily, or whenever you want to catch up)

```powershell
.venv\Scripts\python.exe src\run_job.py players
.venv\Scripts\python.exe src\run_job.py schedule
.venv\Scripts\python.exe src\run_job.py game_logs
.venv\Scripts\python.exe src\run_job.py usage
.venv\Scripts\python.exe src\run_job.py team_logs
.venv\Scripts\python.exe src\run_job.py team_scoring
.venv\Scripts\python.exe src\run_job.py tracking --season 2026-27
.venv\Scripts\python.exe src\run_job.py export
.venv\Scripts\python.exe src\models\run_models.py
.venv\Scripts\python.exe predictor\run.py predict      # use `all` instead of `predict` about once a week, to retrain
.venv\Scripts\python.exe totals\run.py daily           # game totals vs the bookmaker; `train` about once a week, to retrain
```

- With no season option, the season jobs load the **current season** (2026-27). They re-download it whole and upsert, so missing a few days is fine: one run catches up.
- `--season 2026-27` on `tracking` keeps it to this season. Without it, it starts the long backfill of older seasons.
- `run_job.py all` does all of the jobs in one go, but **includes the full tracking backfill** until that is finished.
- Tracking dates from the last 7 days that the NBA hasn't published yet are retried automatically on the next run.

### Load the 2025-26 season

Done 27 Oct 2026. Kept as the template for loading any past season.

```powershell
.venv\Scripts\python.exe src\run_job.py game_logs --season 2025-26
.venv\Scripts\python.exe src\run_job.py usage --season 2025-26
.venv\Scripts\python.exe src\run_job.py team_logs --season 2025-26
.venv\Scripts\python.exe src\run_job.py schedule --season 2025-26
.venv\Scripts\python.exe src\run_job.py export
.venv\Scripts\python.exe src\models\run_models.py
```

Players who retired after 2025-26 but aren't in `dbo.player` won't be included; that's consistent with the other seasons.

### The tracking backfill (one-off, long)

```powershell
.venv\Scripts\python.exe src\run_job.py tracking
```

About 3.5 hours for 2017-18 to 2024-25 (2025-26 took 27 minutes for 208 dates, about 8 seconds a date). Ctrl+C stops it safely; run it again to carry on. Add `--limit 100` to do it in chunks. Afterwards, re-run `export` and `run_models.py`: the tracking stats then join the models and the app automatically.

### After any load

1. Run the [coverage queries](#check-coverage-yourself) and update the tables on this page.
2. Add a row to the [load log](#load-log).
3. Check `etl.job_run` for failures: `SELECT TOP 20 * FROM etl.job_run ORDER BY run_id DESC;`

---

## Check coverage yourself

Paste into SSMS (database `nba`). These produce every number on this page.

```sql
-- Game logs by season and season type
SELECT season, season_type, COUNT(*) AS rows_, COUNT(DISTINCT game_id) AS games,
       MIN(game_date) AS first_date, MAX(game_date) AS last_date
FROM dbo.player_game_log
GROUP BY season, season_type
ORDER BY season, season_type;

-- Every table side by side, per season
SELECT l.season,
       COUNT(*) AS log_rows,
       (SELECT COUNT(*) FROM dbo.player_game_usage u JOIN dbo.player_game_log x
            ON x.player_id = u.player_id AND x.game_id = u.game_id WHERE x.season = l.season) AS usage_rows,
       (SELECT COUNT(*) FROM dbo.team_game_log t WHERE t.season = l.season) AS team_rows,
       (SELECT COUNT(*) FROM dbo.schedule s WHERE s.season = l.season) AS schedule_rows,
       (SELECT COUNT(*) FROM dbo.player_game_tracking t JOIN dbo.player_game_log x
            ON x.player_id = t.player_id AND x.game_id = t.game_id WHERE x.season = l.season) AS tracking_rows,
       (SELECT COUNT(DISTINCT x.game_date) FROM dbo.player_game_log x WHERE x.season = l.season) AS game_dates,
       (SELECT COUNT(*) FROM etl.date_load d WHERE d.dataset = 'tracking' AND d.game_date IN
            (SELECT DISTINCT game_date FROM dbo.player_game_log y WHERE y.season = l.season)) AS tracking_dates_done
FROM dbo.player_game_log AS l
GROUP BY l.season
ORDER BY l.season;

-- Tracking dates with games but not yet done (what the tracking job will fetch next)
SELECT DISTINCT season, game_date
FROM dbo.player_game_log AS l
WHERE NOT EXISTS (SELECT 1 FROM etl.date_load AS d WHERE d.dataset = 'tracking' AND d.game_date = l.game_date)
ORDER BY game_date DESC;

-- Played games in the schedule that have no game logs yet (should be empty after a load)
SELECT s.game_date, s.away_team_tricode + ' @ ' + s.home_team_tricode AS game, s.game_status_text
FROM dbo.schedule AS s
WHERE s.game_status_text LIKE 'Final%'
  AND s.game_id LIKE '002%'                                   -- regular season
  AND s.season IN (SELECT DISTINCT season FROM dbo.player_game_log)
  AND NOT EXISTS (SELECT 1 FROM dbo.player_game_log AS l WHERE l.game_id = s.game_id)
ORDER BY s.game_date;

-- Players
SELECT COUNT(*) AS players, SUM(CAST(is_active AS INT)) AS active, COUNT(birthdate) AS with_birthdate
FROM dbo.player;

-- Last successful run of each job (UTC)
SELECT job_name, MAX(finished_at) AS last_success_utc, COUNT(*) AS successful_runs
FROM etl.job_run
WHERE status = 'success'
GROUP BY job_name
ORDER BY job_name;
```
