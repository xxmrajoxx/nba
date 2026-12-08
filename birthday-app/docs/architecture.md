# Birthday App: architecture

**Status: agreed, 1 December 2026.** The open questions are decided (decisions 7 to 9). Charts and styling are deliberately left until the pages that need them.

## Contents

1. [What we're building](#what-were-building)
2. [How it fits together](#how-it-fits-together)
3. [Folders](#folders)
4. [The data](#the-data)
5. [The API](#the-api)
6. [The front end](#the-front-end)
7. [Testing and CI](#testing-and-ci)
8. [Decisions](#decisions)
9. [Build order](#build-order)
10. [Later](#later)

---

## What we're building

A website for exploring NBA players through their birthdays. Version 1 has four features:

| Feature | The question it answers | Example |
|---|---|---|
| **Birthday twin** | "Which NBA players share my birthday?" | Enter 30 Dec → LeBron James, with career stats |
| **Birthday leaderboard** | "Who plays best on their birthday?" | Players ranked by points on their birthday minus their season average |
| **Tonight's birthday watch** | "Is anyone playing on or near their birthday tonight?" | Tonight's games, with players whose birthday is within 3 days |
| **Birth month effect** | "Are NBA players born in some months more than others?" | A bar chart of players by birth month, against an even spread |

**Out of scope for version 1:** user accounts, editing data, mobile apps, live in-game scores.

---

## How it fits together

```
                          ┌──────────────── this app ───────────────────┐
 nba_api ──▶ existing  ──▶│ SQL Server  ──▶  api/      ──▶  web/          │
 (NBA site)  pipeline     │ dbo tables       FastAPI        React + TS    │
             (src/,       │ + bday views     (JSON)         (browser)     │
             run daily)   └─────────────────────────────────────────────┘

 GitHub Actions: on every pull request, lint and test api/ and web/
```

What happens when someone opens the leaderboard:

1. The browser loads the React app from `web/`.
2. React calls `GET /leaderboard?stat=pts&season=2025-26` on the API.
3. FastAPI runs a SQL query against a `bday` view and checks the result against a Pydantic model.
4. FastAPI returns JSON, and React draws the table.

**The NBA API is never called while answering a request.** It's slow, it limits how many requests you can make, and it often blocks cloud servers. The existing pipeline loads the data into SQL Server ahead of time, and this app only reads from there.

---

## Folders

```
birthday-app/
├── README.md        how to run everything
├── docs/
│   └── architecture.md   this file
├── db/
│   ├── views/       CREATE OR ALTER VIEW scripts for the bday schema
│   └── seed/        a small sample dataset for tests and CI
├── api/             FastAPI backend
│   ├── app/
│   │   ├── main.py       creates the app, CORS, includes routers
│   │   ├── db.py         the database connection
│   │   ├── routes/       one file per feature
│   │   └── schemas.py    Pydantic response models
│   ├── tests/
│   └── pyproject.toml    dependencies (separate from the repo's requirements.txt)
└── web/             React + TypeScript (created with Vite)
    ├── src/
    │   ├── pages/        one per feature
    │   ├── components/   tables, charts, date pickers
    │   └── api/          typed functions that call the API
    └── package.json
```

The CI workflow lives at the repo root in `.github/workflows/birthday-app.yml`, because GitHub only reads workflows from there.

### The independence rule

`birthday-app/` never imports code from `src/` or `app/`. It shares the **database**, not the **code**. That keeps it a project designed from scratch, and you could move it into its own repository later without breaking anything.

---

## The data

### What we read (owned by the existing pipeline)

| Table | Key columns we use | Notes |
|---|---|---|
| `dbo.player` | `player_id`, `full_name`, `birthdate`, `team_id`, `position`, `is_active` | 628 players on 8 Dec 2026, all with birthdates |
| `dbo.player_game_log` | `player_id`, `game_id`, `season`, `season_type`, `game_date`, `pts`, `reb`, `ast`, `minutes`, `ts_pct` | 2017-18 onwards |
| `dbo.schedule` | `game_id`, `game_date`, `game_datetime_est`, `home_team_tricode`, `away_team_tricode`, `game_status_text` | Includes the current season's future games |
| `dbo.team` | `team_id`, team names | For display |

### What we add: the `bday` schema

The app's own SQL lives in a separate schema called `bday`, so it never clashes with the existing `dbo` views. The app reads only from `bday` views, never from `dbo` tables directly. If the pipeline renames a column, only the view needs to change, not the API.

| View | Used by | What it does |
|---|---|---|
| `bday.player` | Birthday twin, birth month | Players with birth month and day split out |
| `bday.birthday_game` | Leaderboard | Each player's games on their birthday, next to their season average |
| `bday.upcoming_game` | Tonight's watch | Future games, with players whose birthday is within 3 days |

The app's database login gets **read-only** access (`SELECT` on schema `bday` only). If the API has a bug, it can't damage the data.

### Things to watch in the data

- **Dates are US dates.** "Tonight" in Sydney is usually the previous US date. The app shows the US date everywhere and labels it as such ("Games on 1 Dec, US date"); see decision 7.
- **29 February birthdays.** In non-leap years they count on 1 March (decision 8). This logic lives in one tested place, with unit tests for both leap and non-leap years. (No player in `dbo.player` had a 29 Feb birthday on 1 Dec 2026. On 7 Dec the daily load added Tyrese Haliburton, born 29 Feb 2000, so this rule now matters for a real player.)
- **Small samples.** A player has at most one birthday game a season, and most seasons none. The leaderboard needs a minimum number of birthday games and should show the sample size next to each player.
- **Birth month bias.** `dbo.player` holds mostly current players (627), not every player in history, which is too few to say much about the relative age effect. Version 1 shows the chart with that caveat. Loading all historical players is in [Later](#later).

---

## The API

FastAPI, with every response described by a Pydantic model. The automatic docs are at `http://localhost:8000/docs`.

| Method and path | Returns | Feature |
|---|---|---|
| `GET /health` | `{"status": "ok", "database": "ok"}` | CI, deployment checks |
| `GET /players?birthday=12-30` | Players born on that day (month-day) | Birthday twin |
| `GET /players/{player_id}` | One player with career averages | Birthday twin |
| `GET /leaderboard?stat=pts&season=2025-26&min_games=1` | Players ranked by birthday game minus season average | Leaderboard |
| `GET /games/upcoming?date=2026-12-01&window_days=3` | Games on that date with players near their birthday | Tonight's watch |
| `GET /birth-months` | Count of players per month | Birth month effect |

**Conventions**

- Paths are nouns, and filters are query parameters.
- Dates are ISO 8601 (`2026-12-01`), and birthdays are `MM-DD`.
- Errors return a status code with a JSON body: `404` when a player doesn't exist, `422` for bad input (FastAPI does this automatically), and `503` when the database is down.
- Every query uses bind parameters, never strings glued together (that's how SQL injection happens).
- Settings come from environment variables. The database connection string is `BDAY_DATABASE_URL`; without it, the API uses the local `nba` database with Windows authentication. Secrets never go in the code or in git.

**Database access:** SQLAlchemy Core over `pyodbc`, writing plain SQL with `text()` and `:name` bind parameters, and plain `def` endpoints rather than `async def` (decision 9).

---

## The front end

React and TypeScript, created with Vite.

| Page | URL | Main components |
|---|---|---|
| Home | `/` | Links to the four features |
| Birthday twin | `/twin/12-30` | `BirthdayInput`, `PlayerCard` |
| Leaderboard | `/leaderboard?stat=pts` | `StatPicker`, `LeaderboardTable` |
| Tonight | `/tonight/2026-12-01` | `DatePicker`, `GameCard`, `BirthdayBadge` |
| Birth months | `/birth-months` | `MonthBarChart` |

**Choices**

- **Routing:** React Router. The state that matters lives in the URL, so links can be shared and refreshing keeps your place.
- **Fetching data:** start with plain `fetch` and `useEffect` to learn how it works, then switch to TanStack Query (caching, loading and error states).
- **Types:** generated from the API's OpenAPI schema with `openapi-typescript`, so the Python and TypeScript sides can't drift apart.
- **Charts:** Recharts, to confirm when building the leaderboard or birth month page (step 4 or 6).
- **Styling:** plain CSS modules to start; whether to add a component library is decided after step 3, once there's a real page to judge.
- **Strict TypeScript:** `"strict": true`, and no `any`.

---

## Testing and CI

| Layer | Tool | What it tests | Needs a database? |
|---|---|---|---|
| API unit | pytest | Logic like birthday windows, 29 Feb, ranking | No |
| API integration | pytest + FastAPI `TestClient` | Each endpoint returns the right JSON and status codes | Yes: the seed data |
| Front end | Vitest + React Testing Library | Components render and respond to clicks | No (API calls are mocked) |
| Linting | ruff (Python), ESLint + Prettier (TS), `tsc --noEmit` | Style and type errors | No |

**GitHub Actions** (`.github/workflows/birthday-app.yml`) runs on every pull request that changes `birthday-app/`:

1. **api job:** start SQL Server in a container (Microsoft's `mcr.microsoft.com/mssql/server` Linux image), load `db/seed/` and `db/views/`, then run ruff and pytest.
2. **web job:** `npm ci`, ESLint, `tsc --noEmit`, Vitest, `npm run build`.

CI never calls the NBA API. The seed data is a handful of real players and games saved as SQL inserts. That's enough to test every endpoint, and it's the same every run.

**Branch rule:** `main` is protected. Changes go in through a pull request, and the pull request can't merge until both jobs pass.

---

## Decisions

A short record of each important decision and the reason for it. Add to this list when you decide something; don't rewrite old entries.

| # | Decision | Why | Alternatives considered |
|---|---|---|---|
| 1 | Build inside the existing repo, in `birthday-app/` | The data and pipeline are already here; one repo is easier to manage while learning | A new repository (cleaner, but slower to get real data) |
| 2 | Read the existing `nba` database; don't write a new ETL for version 1 | Real data from day one; the pipeline already handles NBA API limits | Own ETL into a new database (more learning, weeks before the first page) |
| 3 | No code shared with `src/` or `app/` | Keeps the app self-contained and movable | Importing the existing query helpers (faster, but tangled together) |
| 4 | App SQL lives in its own `bday` schema; the API reads only views | Protects the app from pipeline changes; clear ownership | Querying `dbo` tables directly |
| 5 | Read-only database login for the API | A bug in the API can't change data | Using the same login as the pipeline |
| 6 | Never call the NBA API in a request or in CI | Slow, rate-limited, blocked from cloud IPs | Calling it live with caching |
| 7 | Show games by US date, labelled "US date" | One date that means the same thing to every viewer wherever they are, matching nba.com and box scores; no time-zone conversion code to get wrong | Converting to the viewer's local date (feels natural, but one NBA date can split across two local dates) |
| 8 | 29 Feb birthdays count on 1 March in non-leap years | 1 March is the first day they've completed another year; it keeps them in every season's data | 28 Feb; counting only in leap years (even smaller samples) |
| 9 | SQLAlchemy Core + pyodbc, plain SQL, synchronous endpoints | Connection pooling and safe bind parameters built in; already familiar from the pipeline; traffic is small, so async isn't needed | Plain pyodbc (rebuild pooling yourself); async with aioodbc (harder, less mature) |

---

## Build order

Each step is one branch and one pull request.

| Step | Branch | Done when |
|---|---|---|
| 0 | `bday-docs` | This document is reviewed and the OPEN items are decided or parked |
| 1 | `bday-ci-skeleton` | `api/` and `web/` exist, each with one trivial test; the CI workflow runs and passes |
| 2 | `bday-walking-skeleton` | `GET /health` and `GET /players?birthday=` work against SQL Server; a React page lists the players; tests in CI use the seed data |
| 3 | `bday-twin` | The Birthday twin feature is finished |
| 4 | `bday-leaderboard` | The leaderboard is finished, with the minimum-games rule and sample sizes |
| 5 | `bday-tonight` | Tonight's birthday watch is finished, with the date question settled |
| 6 | `bday-birth-months` | The birth month chart is finished, with its caveat shown |
| 7 | `bday-deploy` | Someone else can open the app from a link |

**Ahead of step 2**, finish TypeScript lessons 02–05 in [learn/typescript/](../../learn/typescript/). Step 2 needs `async`/`await`, `fetch` and modules.

---

## Later

Ideas parked for after version 1:

- **Our own ETL:** load every historical player (not only current ones) into `bday` tables, which makes the birth month analysis meaningful.
- **"At your age":** compare two players at the same age.
- **Age curves:** when players peak, by position.
- **Deploy with Docker:** one container for the API, with `web/` served as static files.
- **Caching:** only once an endpoint has been measured as slow.
