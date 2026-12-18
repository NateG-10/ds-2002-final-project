# ACC Reality Check — Team MNM

DS2002 · Fall 2026

Which ACC men's basketball teams are as good as their records, and which have built their records on easy opponents? We combine Bart Torvik's team ratings with ESPN game results and box scores, keep everything in a SQLite database (`acc.db`), answer six questions with SQL, and publish the results as a web API.

## Team

Nathaniel Garcia, Mouad Tazka, Mohamed Hassan.

| Member | Responsibility |
|---|---|
| Nathaniel Garcia | Ratings CSV and crosswalk; Q1 and Q2; chart 4 |
| Mouad Tazka | ESPN pulls and box scores; Q4 and Q5 |
| Mohamed Hassan | SQLite schema and queries; API and PythonAnywhere; Q3 and Q6 |

## Sources

| Source | URL | Pull dates |
|---|---|---|
| Torvik ratings | https://barttorvik.com/2027_team_results.csv | 2026-11-18, 2026-12-15 |
| ESPN scoreboard | https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard | 2026-11-18 (games on 2026-11-14); 2026-12-15 (the other 44 dates, 2026-11-01 to 2026-12-15) |
| ESPN game summaries | https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary | 2026-12-14 (204 games). One game (event 401921730) was downloaded by a team member in Colab, so its exact request time is not recorded; its metadata file says so. |

The analysis covers games from 2026-11-01 to 2026-12-14. The 2026-12-15 scoreboard is used only to check records against Torvik. Every raw response is saved in `raw/` with a metadata file, and the notebook reads the saved copy when it exists.

## Run

1. Open the repository root in VS Code or Jupyter and select a Python 3.11+ kernel.
2. Install dependencies in the notebook kernel: `%pip install pandas requests matplotlib`.
3. Open [team-notebook.ipynb](team-notebook.ipynb), restart the kernel, and run all cells from the top. Use the repository root as the working directory. Saved raw files are reused, so the run needs no downloads except the API cells in section 6, which call the live API and need an internet connection.

A full run rebuilds `acc.db` with `INSERT OR REPLACE`; the notebook shows that running the load twice leaves every row count unchanged. To run the API's tests, install `pytest` and `httpx`, then run `python -m pytest -q` inside `api/`.

## Database

`acc.db` has the six required tables plus one view:

- `teams`: one row per team in our games (ESPN id and name, Torvik name, ACC flag) — 167 rows.
- `team_crosswalk`: which ESPN or Torvik spelling belongs to which team — 541 rows.
- `ratings`: Torvik ratings for every Division I team on each snapshot date (2026-11-18 and 2026-12-15) — 730 rows.
- `games`: one row per finished game, with the Eastern date, UTC start time, home and away teams and scores, and a neutral-site flag — 205 rows.
- `team_games`: one row per team per game, with margin, shooting totals and estimated possessions — 410 rows.
- `player_games`: one row per player per game, with minutes, points, rebounds, assists, steals, blocks and turnovers — 4,463 rows.
- `team_results` (view): each game from each team's side, used by the SQL for Q1 to Q3 and by the API.

## API

**Live address: https://mohamedh09.pythonanywhere.com** (interactive documentation at [/docs](https://mohamedh09.pythonanywhere.com/docs))

A FastAPI app in [`api/main.py`](api/main.py) that reads only `acc.db` (opened read-only). Every request value reaches SQL through a `?` placeholder, and an unknown input returns a clear 400 or 404.

| Route | What it returns |
|---|---|
| `/teams` | All 18 ACC teams with record, efficiency margin, average opponent Barthag, and a short label |
| `/teams/{team}` | One team's summary and its last five games, with opponent and margin. Takes an id, ESPN name or Torvik name in any case; an unknown team is a 404 |
| `/games?date=YYYY-MM-DD` | Every game on that Eastern date with both teams and both scores; a malformed date is a 400 |
| `/matchup?a=...&b=...` | Both teams' current ratings, the favorite (higher Barthag), and the gap between their efficiency margins |
| `/leaders?stat=...` | ACC players ranked per game by `points`, `rebounds`, `assists`, `steals` or `blocks`, with optional `limit` and `min_games` (default 5); any other stat is a 400 |

The class demo routes `/`, `/time` and `/uva` are served from the same site (`api/demo.py`).

**The team label** in `/teams` and `/teams/{team}` is our own definition. It joins two parts. First, how the record compares with the rating: "Rating ahead of record" if the team's efficiency-margin rank is 4 or more places better than its winning-percentage rank, "Record ahead of rating" in the opposite case, and "Record fits rating" otherwise. Second, schedule difficulty from the average opponent Barthag: the hardest six schedules are "tough", the easiest six "soft", and the rest "average". For example, Pittsburgh is "Record ahead of rating, tough schedule" and Louisville is "Rating ahead of record, tough schedule".

**Updating the live site:** upload a newer `acc.db` (and any changed `main.py` or `demo.py`) to `~/my_fastapi/` on PythonAnywhere, then run `pa website reload --domain MohamedH09.pythonanywhere.com`. To run locally, use `cd api && uvicorn main:app --reload`; it finds `acc.db` in `api/` or in the repository root.

## Reflection

The reflection answers are in section 7, "Reflection," of [team-notebook.ipynb](team-notebook.ipynb).

## Presentation

- Video: **https://drive.google.com/file/d/1HkZA4X_LtYQmOFVUz9AfO806D0Z7Ewbi/view?usp=sharing**
- Slides (if used): **https://docs.google.com/presentation/d/1fHUTGpQ70nhclX0bqKnwzf6LCrP-2Dg5-Zp7xPSwI9I/edit?usp=sharing**
