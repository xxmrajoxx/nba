# What we've learned, and how to explain it in an interview

A study guide for the Birthday App, covering 1–8 December 2026. Each topic has three parts:

1. **What we did:** the steps, in order.
2. **Why we did it that way:** the reasons, which is the part interviewers care about.
3. **Interview questions:** what a senior engineer might ask, with an answer you could give in your own words. Questions marked **(follow-up)** are the harder "dig deeper" questions that come after a good first answer.

A tip for interviews: a good answer usually has three parts. Say **what** you did, **why** you chose it, and **what you gave up** (the trade-off). Seniors listen most closely for the trade-off.

## Contents

1. [Planning: the architecture document](#1-planning-the-architecture-document)
2. [Repository layout: a folder, not a new repo](#2-repository-layout-a-folder-not-a-new-repo)
3. [Python project setup: venv and pyproject.toml](#3-python-project-setup-venv-and-pyprojecttoml)
4. [Why an API, and why FastAPI](#4-why-an-api-and-why-fastapi)
5. [HTTP status codes](#5-http-status-codes)
6. [The /health endpoint](#6-the-health-endpoint)
7. [Connecting to the database](#7-connecting-to-the-database)
8. [GET /players?birthday=](#8-get-playersbirthday)
9. [Testing with pytest](#9-testing-with-pytest)
10. [Git: branches, commits and pull requests](#10-git-branches-commits-and-pull-requests)
11. [CI with GitHub Actions](#11-ci-with-github-actions)
12. [Protecting main](#12-protecting-main)
13. [Linting and formatting with ruff](#13-linting-and-formatting-with-ruff)
14. [Working with real data](#14-working-with-real-data)
15. [Debugging habits](#15-debugging-habits)
16. [Stories for "tell me about a time..." questions](#16-stories-for-tell-me-about-a-time-questions)
17. [What's next](#17-whats-next)

---

## 1. Planning: the architecture document

### What we did

1. Before writing any code, we wrote [architecture.md](architecture.md): the features, how the parts fit together, the folders, the data, the API endpoints, testing, and a build order.
2. We left open questions marked OPEN, then decided them one at a time (US dates, 29 February, how to talk to the database).
3. We recorded each decision in a **Decisions** table: the decision, why, and the alternatives we didn't pick.
4. We merged the document through pull requests (#2 and #3) like any code change.

### Why we did it that way

- **Thinking is cheaper than rewriting.** Changing a sentence in a document takes a minute; changing a design after three endpoints rely on it takes days.
- **A decision record explains the "why" later.** In six months nobody remembers why the API reads views instead of tables. The table says so, and it says what else we considered.
- **A build order keeps steps small.** Each step is one branch and one pull request, so every change is small enough to review and easy to undo.

### Interview questions

**Q: How do you start a new project?**
I write a short design document first: what we're building, what's out of scope, how the parts connect, and the main decisions with their reasons. Then I split the work into small steps that each deliver something working. For the Birthday App, step 1 was only a `/health` endpoint, a test and CI, so the pipeline from code to merge was proven before any real feature.

**Q: What's an architecture decision record (ADR), and why keep one?**
It's a short note of one decision: the context, what we chose, why, and the alternatives. It stops the team re-arguing settled questions and helps new people understand the code. We keep ours as a table, and the rule is to add new rows, not rewrite old ones. If we change our minds, we add a new decision that replaces the old one, so the history stays.

**Q (follow-up): You wrote "out of scope: user accounts". Why write down what you're *not* doing?**
Because scope creep is the most common way projects slip. Writing it down means that when someone asks for logins, there's a clear answer: not in version 1. That makes it a deliberate choice, not an accident.

**Q (follow-up): How detailed should a design doc be?**
Detailed enough to make the expensive-to-change decisions (data, boundaries, how parts talk to each other), and no more. We deliberately left charts and styling until the pages that need them exist, because those decisions are cheap to change later.

---

## 2. Repository layout: a folder, not a new repo

### What we did

1. We put the app in `birthday-app/` inside the existing `nba` repository, which already holds the data pipeline.
2. We set the **independence rule**: `birthday-app/` never imports from `src/` or `app/`. It shares the database, not the code.
3. The CI workflow lives at the repo root in `.github/workflows/`, because GitHub only reads workflows from there.

### Why we did it that way

- **The data is already here.** One repo means one place to clone and one place to manage while learning.
- **The independence rule keeps it movable.** Because nothing is imported across the boundary, the folder could become its own repository later without breaking.
- **Sharing a database is a real-world pattern.** Many teams have one team loading data and another team reading it. The boundary is the database schema, which is why we plan `bday` views (section 7).

### Interview questions

**Q: What's a monorepo, and what are its pros and cons?**
One repository holding several projects. The pros: one place to look, changes that touch several projects land together, and shared tooling. The cons: CI has to work out what changed, permissions are coarser, and projects can get tangled if nobody enforces boundaries. We enforce ours with the independence rule.

**Q (follow-up): If the API can't import the pipeline's code, aren't you duplicating things like the database connection?**
A little, on purpose. Our `db.py` is about 30 lines. Sharing it would couple two projects with different release cycles: a change for the pipeline could break the API. A small amount of duplication is cheaper than the wrong coupling. If both needed the same complex logic, I'd make it a proper shared package with its own versions, not a cross-folder import.

---

## 3. Python project setup: venv and pyproject.toml

### What we did

1. Created a separate virtual environment in `birthday-app/api/.venv`, even though the pipeline already had one.
2. Wrote `pyproject.toml` with:
   - `dependencies`: what the app needs to run (fastapi, uvicorn, sqlalchemy, pyodbc).
   - `[project.optional-dependencies] dev`: what only developers and CI need (pytest, httpx2, ruff).
   - `[tool.pytest.ini_options]` and `[tool.ruff]`: settings for the tools.
3. Installed with `pip install -e ".[dev]"`.
4. Added `*.egg-info/` to `.gitignore`, because `pip install -e` generates it.

### Why we did it that way

- **Separate venvs keep projects from breaking each other.** If the pipeline upgrades pandas, the API isn't affected, and the API's dependency list is honest: it's exactly what the API needs.
- **`pyproject.toml` is the modern standard.** One file holds the dependencies and the tool settings, instead of `requirements.txt`, `setup.py`, `pytest.ini` and so on.
- **Dev extras keep production small.** A production server doesn't need pytest or ruff. Fewer packages means a smaller image and fewer things to patch.
- **`-e` (editable) means no reinstalling.** Your code changes take effect straight away, because pip links to your folder instead of copying it.

### Interview questions

**Q: Why use a virtual environment?**
To isolate each project's packages. Without one, every project on the machine shares one set of packages, and upgrading something for project A can break project B. A venv also makes the dependency list reproducible: if it isn't in `pyproject.toml`, it isn't installed.

**Q: What's the difference between `dependencies` and optional `dev` dependencies?**
`dependencies` are needed to run the app; `dev` are needed to build and check it. CI installs both with `pip install ".[dev]"`; a production image would install only the first.

**Q (follow-up): Our `pyproject.toml` says `fastapi>=0.165`. What's the risk?**
A future version could change behaviour and break us without any change in our code. For an application (rather than a library), the usual fix is a **lock file** that pins every exact version, including the dependencies' own dependencies, with tools like `pip-tools` or `uv`. Then CI and production install exactly what was tested. We haven't added one yet; it's a good next step before deploying.

**Q (follow-up): We hit a case where pytest couldn't find the settings. How would you notice that?**
pytest prints a `configfile:` line at the top. When our `pyproject.toml` was saved in the wrong folder, that line was missing and imports failed. Lesson: check that a config file is *actually being read*, not just that it exists.

---

## 4. Why an API, and why FastAPI

### What we did

1. Created `app/main.py` with `app = FastAPI()` and a route using the `@app.get("/health")` decorator.
2. Ran it with `uvicorn app.main:app --reload`, and opened the automatic docs at `/docs`.
3. Learned that a function without the decorator is invisible to FastAPI: our first `/players` returned 404 because the `@app.get("/players")` line was missing.

### Why we did it that way

- **An API separates the data from the screen.** The React front end (later), a mobile app or another service can all use the same endpoints. The browser never talks to SQL Server directly, so the database isn't exposed to the internet.
- **FastAPI uses Python type hints for real work.** `birthday: str` tells FastAPI to read a query parameter, check it, and document it. You write the type once and get validation, error messages and docs for free.
- **Uvicorn is the server; FastAPI is the framework.** FastAPI describes what to do with a request; Uvicorn listens on the network port and hands requests to it.

### Interview questions

**Q: Why build an API instead of having the website query the database directly?**
Security: the database stays private, and the API only allows the queries we wrote. Reuse: several clients can share one API. A contract: the front end depends on the JSON shape, not on table names, so we can change the database without breaking the site. Scaling: the API and the front end can be deployed and scaled separately.

**Q: Why FastAPI rather than Flask or Django?**
FastAPI turns type hints into validation and OpenAPI docs automatically, and it supports both sync and async code. Flask is smaller but you add validation and docs yourself. Django is a full framework with an ORM, admin and templates, which is great for a server-rendered site with its own database, but more than we need for a JSON API over an existing database.

**Q: What does `@app.get("/health")` actually do?**
It's a decorator: it registers the function below it as the handler for GET requests to `/health`. FastAPI keeps a table of routes; without the decorator, the function exists in Python but isn't in that table, so the URL returns 404.

**Q (follow-up): What's the difference between a path parameter and a query parameter?**
A path parameter identifies a thing: `/players/2544` is one specific player. A query parameter filters or modifies: `/players?birthday=12-30` is a filtered list. Our convention is that paths are nouns and filters are query parameters.

**Q (follow-up): Our endpoints are plain `def`, not `async def`. Doesn't that block the server?**
No. FastAPI runs plain `def` endpoints in a thread pool, so a slow database call blocks one worker thread, not the whole server. `async def` only helps if every slow call inside it is also async; calling blocking pyodbc from an `async def` would actually be worse, because it would block the event loop. pyodbc is synchronous, so plain `def` is the correct choice (decision 9).

---

## 5. HTTP status codes

### What we did

Learned and used the status codes our API returns:

| Code | Meaning | Where we use it |
|---|---|---|
| 200 OK | It worked | `/health` with the database up; `/players` with a valid day, even if the list is empty |
| 404 Not Found | That address doesn't exist | Our `/players` before we added the decorator |
| 422 Unprocessable Content | Your input is invalid | `/players?birthday=banana`, `13-45`, `02-30`, or no birthday at all |
| 500 Internal Server Error | Our code crashed | What an unhandled exception becomes |
| 503 Service Unavailable | We're up, but a dependency isn't | `/health` when the database is down |

### Why we did it that way

- **The status code must tell the truth.** Machines (load balancers, monitoring, the front end) read the code, not the message. A 200 with `{"status": "error"}` in the body looks healthy to every machine.
- **Who's at fault decides the range.** 4xx means the caller made a mistake and retrying the same request won't help. 5xx means the server has a problem and retrying later might.
- **An empty result isn't an error.** `?birthday=02-29` before Haliburton was loaded correctly returned 200 with `[]`: a real day when nobody in the data was born.

### Interview questions

**Q: What's the difference between 4xx and 5xx?**
4xx is the client's fault: bad input, not logged in, not found. 5xx is the server's fault: a bug or a dependency down. It matters for retries and alerting: you'd page someone for a spike in 5xx, not usually for 4xx.

**Q: Should `/players?birthday=13-45` return 200 with an empty list?**
No. `13-45` isn't a date, so it's a client error: 422. If we returned `[]`, the caller couldn't tell "nobody was born that day" from "that day doesn't exist." We hit exactly this: our first version returned `[]`, and we fixed it.

**Q (follow-up): Why 422 and not 400?**
Both are client errors. 400 means the request itself is malformed; 422 means it's well-formed but the values fail validation. FastAPI uses 422 for validation errors by default, and we kept that so our own checks match FastAPI's. Some teams prefer 400 everywhere; the important thing is to be consistent and document it.

**Q (follow-up): Why 503 for a database outage and not 500?**
500 says "we have a bug." 503 says "we're temporarily unable to serve; try again later." That's the honest description, and load balancers and clients treat 503 as retryable.

---

## 6. The /health endpoint

### What we did

1. Started with `/health` returning `{"status": "ok"}`.
2. Made it check the database with `SELECT 1`, returning **200** when the database answers and **503** when it doesn't.
3. Checked both by hand: 200 against the real database, then 503 by pointing `BDAY_DATABASE_URL` at a database called `nope`.

### Why we did it that way

- **Something has to ask "is this server OK?"** Load balancers, container platforms (like AWS ECS), monitoring and deploy scripts all call a health endpoint and act on the status code.
- **"ok" must mean the app can actually do its job.** An API that can't reach its database can't answer any real request, so `/health` reporting 200 would be a lie.
- **`SELECT 1` is the cheapest real check.** It proves the network, login and database all work, without reading any table.

### Interview questions

**Q: Why does an API need a health check?**
So infrastructure can make decisions without a human: a load balancer stops sending traffic to an unhealthy server, a container platform restarts it, a deployment waits for new servers to be healthy before switching traffic over, and monitoring alerts someone.

**Q: What's the difference between liveness and readiness?**
**Liveness** asks "is the process alive, or stuck?" If it fails, restart it. **Readiness** asks "can it serve traffic right now?" If it fails, stop sending requests to it, but don't restart it. They're often separate endpoints, like `/health/live` and `/health/ready`.

**Q (follow-up): Our `/health` checks the database. If we host on AWS ECS behind a load balancer and point the health check at it, what can go wrong?**
If the database goes down, *every* container fails its health check at once. ECS replaces them, the new ones also fail, and you get a restart loop that adds load just as you're trying to recover. Restarting the API can't fix the database. The safer design: liveness (used for restarts) doesn't check dependencies; readiness (used for routing traffic and alerts) does. For a single small app our combined check is fine, but I'd split it before production.

**Q (follow-up): Should the health check run a heavy query?**
No. It's called every few seconds by several systems. It should be cheap, quick and have a timeout. `SELECT 1` fits.

---

## 7. Connecting to the database

### What we did

1. Added SQLAlchemy and pyodbc to the dependencies.
2. Wrote `app/db.py`:
   - `get_engine()` creates the engine **once**, using `@lru_cache`.
   - The connection string comes from the `BDAY_DATABASE_URL` environment variable, with a local default.
   - `pool_pre_ping=True` checks that a pooled connection still works before using it.
3. Later, moved the `/players` SQL into `db.players_born_on()`, so every SQL query lives in `db.py`.

### Why we did it that way

- **SQLAlchemy Core with plain SQL (decision 9).** We get connection pooling and safe bind parameters, but we still write and read real SQL. We don't need a full ORM for read-only queries.
- **One engine per process.** An engine holds a **pool** of open connections. Opening a connection to SQL Server is slow (network, login), so reusing them is much faster. Creating an engine per request would throw that away.
- **Created lazily.** The engine is only made the first time it's needed. That's why our tests and CI never touch a database: the tests replace the functions that would create it.
- **Settings from the environment.** The same code runs on your laptop, in CI and in production; only the environment variable changes. Passwords never go in code or git.
- **`pool_pre_ping`.** Databases and networks drop idle connections. The ping replaces a dead connection before your query uses it, instead of failing the user's request.

### Interview questions

**Q: What's connection pooling and why does it matter?**
Keeping a set of open database connections and lending them out to requests. Opening a connection costs a network round trip and a login, often more time than the query itself. A pool pays that cost once and reuses it.

**Q: Why read the connection string from an environment variable?**
Configuration changes between environments; code shouldn't. It also keeps secrets out of the repository. Our repo is public, so a password in the code would be visible to everyone, forever, in the git history. That's the "config in the environment" rule from the Twelve-Factor App.

**Q: Why SQLAlchemy Core instead of the ORM, or raw pyodbc?**
Raw pyodbc means building pooling and parameter handling ourselves. The ORM maps tables to classes, which shines when you create and update objects with relationships. We only read data with specific queries, so Core gives us pooling and safety while keeping the SQL visible.

**Q (follow-up): `database_is_up()` catches `Exception` and returns False. Is that OK?**
For a health check, yes: any failure means "not healthy," and the check must never crash. Elsewhere, catching every exception hides bugs. The improvement I'd make is to **log** the exception before returning False, so whoever is on call can see *why* it's down.

**Q (follow-up): The architecture says the API reads only from `bday` views, but `/players` reads `dbo.player` directly. Why the gap?**
We built the simplest working version first to learn the steps. The plan is to create `bday.player` and point the query at it. The view is a stable contract: if the pipeline renames a column, we change one view, not the API. It also lets us give the API a read-only login with access to that schema only (decision 5).

---

## 8. GET /players?birthday=

### What we did

1. Added the route. FastAPI reads `birthday` from the query string because it's a function parameter.
2. Added a **pattern rule**, `Query(pattern=r"^\d{2}-\d{2}$")`, so FastAPI rejects `banana` and a missing value with 422.
3. Found that `13-45` passed the pattern and returned `[]`. Added `parse_birthday()`, which checks for a real day using `date.fromisoformat(f"2000-{birthday}")` and raises `HTTPException(422)` if the day doesn't exist.
4. Used **bound parameters** (`:month`, `:day`) in the SQL and `ORDER BY full_name`.
5. **Refactored**: moved the SQL into `db.players_born_on()`, so the route only deals with HTTP. Checked by hand that nothing changed.

### Why we did it that way

- **Validation in layers.** The pattern checks the *shape* (two digits, a dash, two digits); `parse_birthday` checks the *meaning* (is it a real day?). Each layer catches what the one before can't, and both stop bad input before any SQL runs.
- **Year 2000 because it's a leap year.** With a non-leap year, `02-29` would be rejected, and Haliburton couldn't be looked up.
- **`Annotated[str, Query(...)]`.** It's FastAPI's recommended style, and it avoids ruff rule B008 (calling a function in a default value).
- **`from None`** hides Python's `ValueError` behind our clearer message, and satisfies ruff rule B904.
- **Bound parameters prevent SQL injection.** The SQL text and the values travel to the database separately, so a value can never change the query.
- **`ORDER BY`** makes the order the same every time. Without it, SQL Server can return rows in any order, which makes tests flaky and the page jumpy.
- **Routes deal with HTTP; `db.py` deals with SQL.** That made the route easy to test with a fake (section 9) and keeps all the SQL in one place.

### Interview questions

**Q: What's SQL injection and how do you prevent it?**
When user input is pasted into SQL text, the input can change the query. For example, `"'; DROP TABLE player; --"` turns a filter into a delete. The fix is **parameterised queries**: the SQL has placeholders like `:month`, and the values are sent separately, so the database always treats them as data, never as SQL. Never build SQL with f-strings or `+`.

**Q: Where should input validation happen?**
At the edge, as early as possible, before the input reaches business logic or the database. We have two layers: FastAPI checks the format, and our function checks that the date is real. In both cases the database never sees bad input.

**Q: Why did you move the SQL out of the route?**
Separation of concerns. The route translates HTTP to a function call and back; `db.py` knows SQL. That makes each piece easy to test on its own (we fake `players_born_on` in route tests), and when we switch from `dbo.player` to `bday.player` only one function changes.

**Q (follow-up): `WHERE MONTH(birthdate) = :month` wraps the column in a function. What's the performance issue?**
SQL Server can't use an index on `birthdate` when the column is inside a function, so it scans every row. With 628 players that's instant. With millions of rows I'd add birth month and birth day as computed columns (or put them in the `bday.player` view over an indexed table) and index those. The general principle: measure before optimising, but know where the slow parts will be.

**Q (follow-up): Two players with the same name. Is `ORDER BY full_name` enough?**
Not quite: rows that tie can come back in either order. Adding a unique tiebreaker, `ORDER BY full_name, player_id`, makes it fully deterministic.

**Q (follow-up): The route returns `list[dict]`. What would you change?**
Add a **Pydantic response model** (planned in the architecture). It documents the exact JSON shape in `/docs`, removes any column we didn't mean to expose, validates our own output, and later lets us generate TypeScript types for the React app from the API.

---

## 9. Testing with pytest

### What we did

1. Wrote tests with FastAPI's `TestClient`, which sends fake requests to the app in the same process, with no server or network needed.
2. Made a test **fail on purpose** (expecting `"okay"` instead of `"ok"`) to see that it can fail.
3. Used **`monkeypatch`** to replace `db.database_is_up` and `db.players_born_on` with fakes, so no test needs a database.
4. Had a fake **record its calls** (`calls.append((month, day))`) to prove the route sent the right month and day.
5. Used **`@pytest.mark.parametrize`** to run one test against four bad values.
6. Ended with 9 tests: 2 for `/health`, 7 for `/players`.

### Why we did it that way

- **Tests let you change code without fear.** The refactor in section 8 was safe because the tests proved the behaviour didn't change.
- **A test that has never failed might not be testing anything.** Seeing it fail once proves it's connected to the code.
- **Fakes make tests fast and runnable anywhere.** GitHub Actions has no SQL Server. Faking the database layer lets us test the HTTP logic (routing, validation, status codes, JSON) in milliseconds.
- **The fake lives inside the test.** A function defined inside another can use the outer function's variables (a **closure**), so the fake can write into the test's `calls` list. Each test gets its own fake and its own list, so nothing leaks between tests.
- **Recording calls catches bugs the response can't.** If the route swapped month and day, the fake would still return LeBron, and only `assert calls == [(12, 30)]` would notice.
- **`parametrize` avoids copy-paste.** One test, four runs, each reported separately, so you see exactly which value failed.

### Interview questions

**Q: Why write tests at all?**
To prove the code works today, and to know straight away when a change breaks it tomorrow. Tests also document behaviour: `test_players_accepts_29_february` says more than a comment would. And they make refactoring safe.

**Q: What's the difference between a unit test and an integration test?**
A unit test checks one piece in isolation, with its dependencies replaced by fakes. That's our current tests: real routing and validation, fake database. An integration test checks pieces working together for real, such as the API against a real SQL Server with known seed data. Unit tests are fast and pinpoint failures; integration tests catch the problems that only appear when things connect.

**Q: What's monkeypatching, and what's the risk?**
Temporarily replacing something, usually a function, for the length of one test; pytest's `monkeypatch` puts it back afterwards. The risk is that the fake doesn't behave like the real thing. Our fakes return a Python `date`, like the real query, so we still test the JSON conversion. But nothing tests that our *SQL* is correct. That's the job of integration tests with seed data, which is our next testing step.

**Q (follow-up): We patch `db.players_born_on`, and `main.py` calls `db.players_born_on(...)`. Why would the patch fail if `main.py` said `from app.db import players_born_on`?**
Because `from ... import` copies a reference into `main.py` when the module loads. Patching `db.players_born_on` afterwards changes the name in `db`, but `main.py` still holds the original function. Calling it as `db.players_born_on` looks the name up at call time, so the patch takes effect. Rule: **patch where it's looked up.**

**Q (follow-up): How do you know your tests are good enough?**
Coverage tools show which lines run, but 100% coverage doesn't mean correct. I check that each behaviour has a test, including the edges: missing input, bad formats, impossible dates, the leap day, an empty result. For `/players`, the untested part is the SQL itself, and I'd cover that with integration tests.

**Q (follow-up): What makes a test "flaky", and how did we avoid it?**
A flaky test passes sometimes and fails sometimes without code changes, usually because it depends on time, order, network or shared state. We avoided it by not touching a real database, using `ORDER BY` so results always come back in the same order, and giving each test its own fake and its own `calls` list.

---

## 10. Git: branches, commits and pull requests

### What we did

The same loop for every change:

```
git switch main
git pull
git switch -c bday-<feature>
# edit, run checks
git diff                     # read your own change first
git add <files by name>
git commit -m "Say what the change does"
git push -u origin bday-<feature>
# open PR -> wait for green -> merge -> switch main -> pull
```

We did this for PRs #2 to #9.

### Why we did it that way

- **Branches keep `main` always working.** Unfinished work lives on its own branch.
- **Pull requests are where checks and reviews happen.** CI runs on the PR before anything reaches `main`.
- **`git diff` before committing** caught several real problems: an empty file that wasn't saved, a typo (`ruff=>0.17`), a duplicate list.
- **Add files by name, not `git add .`.** It keeps out things that don't belong: the scratch `sql-test.py`, the personal `.vscode/` folder, and `DATA_LOADS.md` from the other project.
- **Commit messages say what the change does,** like "Check the database in /health and return 503 when it is down", so the history reads like a changelog.

### Interview questions

**Q: Describe your Git workflow.**
Short-lived feature branches from `main`, one small change per branch, a pull request with CI checks, merge when green, delete the branch, pull `main`. `main` is protected, so nothing reaches it any other way.

**Q: Why small pull requests?**
They're easier to review well, quicker to merge, less likely to conflict, and easy to revert if something goes wrong. A 50-line PR gets a real review; a 2,000-line PR gets "looks good to me."

**Q: What should never be committed?**
Secrets (passwords, keys, `.env` files), generated files (`*.egg-info/`, `__pycache__/`, `.venv/`), personal editor settings, and scratch files. Once something is pushed to a public repo, assume it's been copied, even if you delete it later. A leaked secret must be rotated, not just removed.

**Q (follow-up): What's the difference between merge, squash merge and rebase?**
A merge commit keeps every commit from the branch and adds one that joins them. A squash merge combines the branch into a single commit on `main`, so it's tidy but loses the small steps. A rebase replays the branch's commits on top of `main` for a straight line. Many teams squash-merge small PRs so `main` has one commit per change.

---

## 11. CI with GitHub Actions

### What we did

1. Wrote [.github/workflows/birthday-app.yml](../../.github/workflows/birthday-app.yml) with one job, `api`:
   - check out the code
   - set up Python 3.12
   - `pip install ".[dev]"`
   - `ruff check .`, `ruff format --check .`, `pytest`
2. Triggers: every pull request, and pushes to `main` that change `birthday-app/`.
3. Fixed an empty workflow file that was committed by mistake (GitHub: "No event triggers defined").

### Why we did it that way

- **CI (Continuous Integration) runs the checks on a clean machine every time.** "It works on my laptop" isn't proof: your laptop has extra packages, files and settings. CI starts from nothing, so it proves the repo itself is complete.
- **Cheap checks first.** Ruff takes a second, so it runs before pytest and fails fast.
- **CI checks; it never changes code.** That's why it runs `ruff format --check`, not `ruff format`.
- **CI never calls the NBA API or a real database.** That keeps it fast, free and the same every run (decision 6).

### Interview questions

**Q: What's CI and why use it?**
Continuous Integration: automatically building and testing every change before it's merged. It catches mistakes early, when they're cheapest to fix, and it means `main` is always in a working state.

**Q: What's the difference between CI and CD?**
CI checks every change (lint, test, build). CD, Continuous Delivery or Deployment, takes changes that passed and releases them automatically: delivery means ready to deploy with one click, deployment means deployed with no click. We have CI; deployment is step 7 of the build order.

**Q (follow-up): How would you speed up a slow CI pipeline?**
Cache dependencies (`setup-python` can cache pip), run independent jobs in parallel (later `api` and `web`), run fast checks first, only run jobs affected by the change, and split slow test suites across machines. Measure first to see which step actually takes the time.

**Q (follow-up): How would you run integration tests against SQL Server in CI?**
Start SQL Server as a **service container** in the job (Microsoft publishes a Linux image), run scripts to create the `bday` views and load a small seed dataset, then run pytest against it. That's the plan in the architecture doc.

---

## 12. Protecting main

### What we did

1. Created a GitHub **ruleset**, `protect-main`, on the default branch:
   - a pull request is required (0 approvals, since it's a one-person project)
   - the `api` check must pass
   - force pushes are blocked, and deleting the branch is restricted
   - nobody can bypass it, including the owner
2. Tested it: a direct `git push` to `main` was rejected with `GH013`.
3. Hit a trap: the workflow only ran on PRs that changed `birthday-app/` (a `paths` filter). A PR that only changed the pipeline would wait forever for a required check that never started. We removed `paths` from the `pull_request` trigger (PR #6).

### Why we did it that way

- **Rules are stronger than good intentions.** Before the ruleset, PR #4 was merged before its check finished, with a broken workflow. Now that can't happen.
- **No bypass, even for the owner.** The point is that the rule applies when you're in a hurry, which is exactly when mistakes happen.
- **Test your safety net.** We didn't assume the rule worked; we tried to break it and saw the rejection.

### Interview questions

**Q: Why protect the main branch?**
So every change to `main` has been through a pull request and passed CI. `main` stays deployable, and nobody can accidentally push broken code or rewrite history with a force push.

**Q: Why require a status check even on a solo project?**
Because I'm the person most likely to merge in a hurry. It happened: PR #4 was merged with an empty workflow file because I didn't wait for the check. The rule makes the safe path the only path.

**Q (follow-up): Explain the required-check-plus-`paths` deadlock.**
A required check has to *report* before the PR can merge. If the workflow has a `paths` filter and the PR doesn't touch those paths, the workflow never starts, so the check never reports, and the PR shows "Expected: waiting" forever. Fixes: run the workflow on every PR (what we did; it's quick), or keep the filter and add a small job that always reports success when nothing relevant changed.

---

## 13. Linting and formatting with ruff

### What we did

1. Added ruff to the dev dependencies, with line length 100 and rule sets `E`, `F`, `I`, `B`, `UP`.
2. Added `ruff check .` and `ruff format --check .` to CI before pytest.
3. Met real rules along the way: E501 (line too long), I001 (import order), F401 (unused import), B008 (function call in a default value), B904 (raise inside except without `from`).

### Why we did it that way

- **A linter finds bugs before tests do.** `F` (pyflakes) catches unused imports and undefined names; `B` (bugbear) catches common Python traps.
- **A formatter ends style arguments.** Nobody reviews spacing or quotes; the tool decides. Reviews focus on logic.
- **Lint and format are different jobs.** `ruff check` asks "is this code risky or wrong?" `ruff format` asks "is it laid out the standard way?"
- **`--check` versus fixing.** `ruff format --check` only reports (for CI); `ruff format` rewrites files (for you). Same for `ruff check` versus `ruff check --fix`.

| Rule set | Name | Catches |
|---|---|---|
| E | pycodestyle | Style errors such as lines that are too long |
| F | pyflakes | Unused imports, undefined names |
| I | isort | Imports in three sorted groups: standard library, installed packages, our code |
| B | flake8-bugbear | Likely bugs, such as mutable or computed default arguments |
| UP | pyupgrade | Old syntax that has a modern replacement |

### Interview questions

**Q: What's the difference between a linter and a formatter?**
A linter looks for code that's likely wrong or risky: unused imports, undefined names, dangerous patterns. A formatter only changes layout and never changes behaviour. We use ruff for both.

**Q: Why enforce formatting in CI instead of trusting people?**
People forget, editors differ, and style comments waste review time. With the check in CI, every file is consistent and diffs only show real changes.

**Q (follow-up): What does B008 protect against?**
Python evaluates default argument values **once**, when the function is defined, not on every call. A default like `def f(items=[])` shares one list between all calls, which is a classic bug. B008 flags function calls in defaults for that reason. FastAPI's `Query(...)` is actually safe there, but `Annotated[str, Query(...)]` is FastAPI's recommended style anyway, and it keeps the rule on for everything else.

**Q (follow-up): Why B904, `raise ... from None`?**
When you raise inside `except`, Python attaches the original exception as "during handling of the above exception, another exception occurred." `from err` says "this was caused by that," and `from None` says "this replaces it." B904 makes you choose deliberately. We chose `from None` because the `ValueError` from the date parser adds nothing to our 422 message.

---

## 14. Working with real data

### What we did

1. Decided the app **never calls nba_api while answering a request** or in CI. The pipeline loads data ahead of time; the API only reads SQL Server (decision 6). A separate loader for all ~5,000 historical players with nba_api is planned as its own ETL later.
2. Decided to show **US dates**, labelled "US date" (decision 7).
3. Decided **29 February birthdays count on 1 March in non-leap years** (decision 8).
4. Checked the data before building: on 1 December, no player had a 29 Feb birthday. On 8 December, Tyrese Haliburton (born 29 Feb 2000) was in the table, added by the 7 December daily load.

### Why we did it that way

- **External APIs are slow, rate-limited and unreliable.** stats.nba.com often blocks cloud servers. If a page depended on it, our site would be down whenever it was. Loading ahead of time turns their problem into a stale-data problem, which is far better than an outage.
- **One date that means the same to everyone.** An NBA game on 1 Dec US time is 2 Dec in Sydney. Converting time zones per viewer splits one game night across two local dates.
- **Edge cases arrive eventually.** We wrote the 29 Feb rule when no player needed it. A week later one did.

### Interview questions

**Q: Why not call the NBA API directly from your endpoint?**
Every request would be as slow as their API, we'd hit rate limits as traffic grew, and their outages would become ours. Instead, a scheduled ETL job loads the data into our database, and the API reads from there. Reads become fast and predictable, and if the source is down we serve slightly old data instead of errors.

**Q: What's ETL?**
Extract, Transform, Load: pull data from a source, clean and reshape it, and load it into a database. The existing pipeline does this daily with staging tables and `MERGE`, so re-running a day updates rows instead of duplicating them (that property is called **idempotent**).

**Q (follow-up): How do you handle dates and time zones?**
Store unambiguous values (UTC timestamps, or dates with a stated meaning), convert only at the edges, and label what you show. We show the US date because that's the date the game "belongs to" on nba.com and in box scores, and we say so on screen so no one is confused.

**Q (follow-up): Tell me about an edge case you planned for.**
Leap-day birthdays. We decided they count on 1 March in non-leap years, because that's when the person has completed another year, and wrote it down even though no player had that birthday. A week later the daily load added Tyrese Haliburton, born 29 Feb 2000. We also made the birthday parser use the year 2000, a leap year, so `02-29` is accepted. Lesson: facts about data are only true on the day you check them.

---

## 15. Debugging habits

Habits we used, each tied to a real problem we had:

| Habit | The problem it solved |
|---|---|
| **Save the file, and turn on Auto Save** | An empty `main.py` caused "Attribute app not found"; an empty workflow was committed; ruff "wasn't installed" because `pyproject.toml` wasn't saved |
| **Read tracebacks from the bottom up** | The last line says what went wrong (`ModuleNotFoundError`, `TOMLDecodeError: Cannot overwrite a value`); the lines above show where |
| **Check that the config is found** | pytest's missing `configfile:` line showed `pyproject.toml` was in the wrong folder |
| **Read the diff before committing** | Caught `ruff=>0.17` and a duplicate `dependencies` list |
| **Know which Python you're running** | A script failed because VS Code's Run button used the pipeline's venv, not the API's |
| **Check the data, not your memory** | "No one has a 29 Feb birthday" was true on 1 Dec and false on 8 Dec |
| **Test each layer** | `13-45` returned `[]` because the pattern, Python and SQL all allowed it; asking "which layer should catch this?" found the fix |

### Interview question

**Q: How do you approach a bug you don't understand?**
Reproduce it reliably first. Read the error message fully, starting from the bottom of the traceback. Check the boring causes (is the file saved, am I in the right environment, is the config being read?) before the clever ones. Change one thing at a time. Once it's fixed, add a test so it can't come back.

---

## 16. Stories for "tell me about a time..." questions

Interviewers ask behavioural questions. Answer with **STAR**: **S**ituation, **T**ask, **A**ction, **R**esult, and finish with what you learned.

**"Tell me about a mistake you made."**
- *Situation:* I set up CI for my FastAPI project with GitHub Actions.
- *Task:* Get the workflow merged and running on every pull request.
- *Action:* I committed the workflow file without saving it, so it was empty, and merged the pull request before the check had finished. GitHub reported "No event triggers defined." I fixed the file in a follow-up PR, started reading `git diff` before every commit, and added a branch ruleset so `main` needs a passing check before any merge.
- *Result:* Every change since has gone through a green check; a direct push to `main` is now rejected.
- *Learned:* Fix the process, not just the instance. A rule beats remembering to be careful.

**"Tell me about a time you found a problem in your own design."**
- *Situation:* I made the CI check required for merging to `main`.
- *Task:* Make sure every pull request could still merge.
- *Action:* I noticed the workflow had a `paths` filter, so PRs that didn't touch the app would never start the check, and a required check that never reports blocks the PR forever. I removed the filter for pull requests, since the job takes under a minute.
- *Result:* Every PR gets a check result, and nothing is stuck.
- *Learned:* Think about how two features interact, not only each on its own.

**"Tell me about handling bad input."**
- *Situation:* My `/players?birthday=MM-DD` endpoint validated the format with a regex.
- *Task:* Make sure invalid dates were rejected.
- *Action:* Testing by hand, I found `13-45` passed the regex and returned an empty list with 200, which looked the same as a real day with no players. I added a second check that parses the date with a leap year, so `02-29` is valid but `02-30` and `13-45` get a 422, and wrote parametrized tests for each case.
- *Result:* Callers can tell "no players" apart from "not a date," and the database never sees invalid input.
- *Learned:* Validate meaning, not just shape, and test the edges.

---

## 17. What's next

- **`bday` schema views** and a read-only database login (decisions 4 and 5).
- **Pydantic response models** for every endpoint.
- **Integration tests**: SQL Server in CI with seed data, so the SQL itself is tested.
- **`GET /players/{player_id}`** with career averages (Birthday twin, build step 3).
- **Split `/health`** into liveness and readiness before deploying.
- **TypeScript lessons 02–05**, then the React front end in `web/`.
- **Our own ETL** with nba_api for every historical player (birth month feature).
- **A lock file** for exact, repeatable installs before deploying.
