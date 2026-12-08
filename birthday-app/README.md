# Birthday App

A website for exploring NBA players through their birthdays, built from scratch with **FastAPI**, **SQL Server**, and later **React + TypeScript**, with **GitHub Actions** for CI.

It reads the `nba` database that the pipeline in the rest of this repo loads every day. It never imports that pipeline's code: the two share the database, not the code.

- The plan, decisions and build order: [docs/architecture.md](docs/architecture.md)
- What we've learned so far, with interview questions: [docs/what-we-learned.md](docs/what-we-learned.md)

## Status

| Part | State |
|---|---|
| `api/` (FastAPI) | `GET /health` and `GET /players?birthday=` work against the local database |
| CI | Every pull request runs ruff and pytest; `main` only accepts changes through a pull request with a green `api` check |
| `bday` schema views | Not yet; `/players` reads `dbo.player` directly for now |
| `web/` (React + TypeScript) | Not started; waiting for the TypeScript lessons in [learn/typescript/](../learn/typescript/) |

## The API

| Method and path | Returns | Status codes |
|---|---|---|
| `GET /health` | `{"status": "ok", "database": "ok"}` | `200` when the database answers, `503` when it doesn't |
| `GET /players?birthday=12-30` | Players born on that day, sorted by name: `player_id`, `full_name`, `birthdate` | `200` (an empty list if nobody was born that day), `422` if `birthday` is missing, not `MM-DD`, or a day that never exists such as `13-45` or `02-30` |

`02-29` is a valid birthday (Tyrese Haliburton was born on 29 February 2000).

FastAPI writes interactive docs for every endpoint at http://127.0.0.1:8000/docs.

## Running it on your computer

You need the local SQL Server with the `nba` database (see the [main README](../README.md#setup)), the ODBC Driver 17 for SQL Server, and Python 3.12.

All commands run from `birthday-app/api` in PowerShell.

**First time only:** create the app's own virtual environment and install it with the dev tools.

```powershell
cd C:\Users\andre\PycharmProjects\ajo\nba\birthday-app\api
..\..\.venv\Scripts\python.exe -m venv .venv     # uses the pipeline's Python 3.12
.venv\Scripts\activate
pip install -e ".[dev]"
```

**Every time:**

```powershell
.venv\Scripts\activate
uvicorn app.main:app --reload
```

Then open http://127.0.0.1:8000/health. `--reload` restarts the server whenever you save a file. Press Ctrl+C to stop it.

### Pointing it at a different database

The connection string comes from the `BDAY_DATABASE_URL` environment variable. Without it, the API uses the local `nba` database with Windows authentication.

```powershell
$env:BDAY_DATABASE_URL = "mssql+pyodbc://@localhost/nba?driver=ODBC+Driver+17+for+SQL+Server&trusted_connection=yes"
```

## Checks (the same ones CI runs)

```powershell
ruff check .            # lint: real code problems
ruff format --check .   # layout only; reports, changes nothing
pytest                  # tests; none of them need a database
```

To let ruff fix what it can:

```powershell
ruff check --fix .
ruff format .
```

The tests replace the database functions with fakes (pytest's `monkeypatch`), so they run anywhere, including GitHub Actions, which has no SQL Server.

## Folders

```
birthday-app/
├── README.md            this file
├── docs/
│   ├── architecture.md  the plan and the decisions
│   └── what-we-learned.md
└── api/
    ├── app/
    │   ├── main.py      the routes: /health and /players
    │   └── db.py        the database connection and every SQL query
    ├── tests/
    │   ├── test_health.py
    │   └── test_players.py
    └── pyproject.toml   dependencies, dev tools, pytest and ruff settings
```

The CI workflow is at the repo root in [.github/workflows/birthday-app.yml](../.github/workflows/birthday-app.yml), because GitHub only reads workflows from there.

## Making a change

`main` is protected, so every change goes through a pull request:

```powershell
git switch main
git pull
git switch -c bday-<what-you-are-doing>
# ...edit, then run the three checks above...
git add <the files you changed>
git commit -m "Say what the change does"
git push -u origin bday-<what-you-are-doing>
```

Open the pull request on GitHub, wait for the green `api` check, merge, then `git switch main` and `git pull`.
