"""
ACC Reality Check API (DS2002 capstone, Team MNM).

Read-only JSON views of the SQLite database built by team-notebook.ipynb.

  GET /teams                      18 ACC teams: record, efficiency margin, average
                                  opponent Barthag, and a short label
  GET /teams/{team}               one team's summary + its last five games (404 if unknown)
  GET /games?date=YYYY-MM-DD      every game on that Eastern date
  GET /matchup?a=...&b=...        both teams' ratings, the favorite, the efficiency-margin gap
  GET /leaders?stat=...           ACC players ranked per game (points, rebounds, assists,
                                  steals, blocks); anything else is a 400

The class demo routes (/, /time, /uva) are mounted from demo.py.

Run locally:   cd api && uvicorn main:app --reload     then open /docs
"""
from __future__ import annotations

import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:  # lets `import demo` work however uvicorn is started
    sys.path.insert(0, str(HERE))

from demo import router as demo_router  # noqa: E402

DB_CANDIDATES = [
    os.environ.get("ACC_DB", ""),
    str(HERE / "acc.db"),          # deployed: copy of acc.db next to main.py
    str(HERE.parent / "acc.db"),   # local: repository root
]

app = FastAPI(
    title="ACC Reality Check API",
    description=(
        "Which ACC men's basketball teams are as good as their records? "
        "Read-only views of ESPN game results and Torvik ratings, "
        "plus the class demo routes (/, /time, /uva)."
    ),
    version="1.0.0",
)


# ---------------------------------------------------------------- database
def db_path() -> Optional[str]:
    for candidate in DB_CANDIDATES:
        if candidate and os.path.exists(candidate) and os.path.getsize(candidate) > 0:
            return candidate
    return None


def query(sql: str, params: Any = ()) -> List[Dict[str, Any]]:
    """Run one read-only query on a fresh connection. Values only ever go in
    through placeholders; column names come from the whitelists below."""
    path = db_path()
    if path is None:
        raise HTTPException(status_code=503, detail="acc.db was not found next to the API")
    conn = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    try:
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def rnd(row: Dict[str, Any], digits: Dict[str, int]) -> Dict[str, Any]:
    for key, places in digits.items():
        if row.get(key) is not None:
            row[key] = round(row[key], places)
    return row


# One row per team: record from our games, rating from the newest snapshot, and the
# average Barthag of the opponents it has played (unrated opponents are counted, not averaged).
TEAM_SUMMARY_SQL = """
WITH rec AS (
    SELECT team_id,
           COUNT(*)                                   AS games,
           SUM(points_for > points_against)           AS wins,
           SUM(points_for < points_against)           AS losses,
           AVG(points_for - points_against)           AS avg_margin,
           AVG(points_for)                            AS ppg,
           AVG(points_against)                        AS opp_ppg
    FROM team_results
    GROUP BY team_id
), opp AS (
    SELECT g.team_id,
           AVG(r.barthag)                                        AS avg_opponent_barthag,
           SUM(CASE WHEN r.barthag IS NULL THEN 1 ELSE 0 END)    AS unrated_opponent_games
    FROM team_results g
    JOIN teams o ON o.team_id = g.opponent_id
    LEFT JOIN ratings r
           ON r.torvik_name = o.torvik_name
          AND r.snapshot_date = (SELECT MAX(snapshot_date) FROM ratings)
    GROUP BY g.team_id
)
SELECT t.team_id, t.espn_name AS team, t.torvik_name, t.is_acc,
       COALESCE(rec.games, 0)  AS games,
       COALESCE(rec.wins, 0)   AS wins,
       COALESCE(rec.losses, 0) AS losses,
       CASE WHEN rec.games > 0 THEN 1.0 * rec.wins / rec.games END AS win_pct,
       rec.avg_margin, rec.ppg, rec.opp_ppg,
       r.snapshot_date AS rating_date,
       r.adjoe, r.adjde, r.adjoe - r.adjde AS efficiency_margin,
       r.barthag, r.national_rank, r.sos, r.adjt,
       opp.avg_opponent_barthag, opp.unrated_opponent_games
FROM teams t
LEFT JOIN rec ON rec.team_id = t.team_id
LEFT JOIN opp ON opp.team_id = t.team_id
LEFT JOIN ratings r
       ON r.torvik_name = t.torvik_name
      AND r.snapshot_date = (SELECT MAX(snapshot_date) FROM ratings)
"""

SUMMARY_ROUNDING = {
    "win_pct": 3, "avg_margin": 2, "ppg": 1, "opp_ppg": 1,
    "adjoe": 1, "adjde": 1, "efficiency_margin": 1, "barthag": 4, "sos": 3, "adjt": 1,
    "avg_opponent_barthag": 3,
}


def team_summaries(where: str = "", params: Any = ()) -> List[Dict[str, Any]]:
    rows = query(TEAM_SUMMARY_SQL + where, params)
    for row in rows:
        row["is_acc"] = bool(row["is_acc"])
        row["record"] = f"{row['wins']}-{row['losses']}"
        rnd(row, SUMMARY_ROUNDING)
    return rows


def find_team(name: str) -> Dict[str, Any]:
    """Match an id, ESPN name, Torvik name or crosswalk alias, ignoring case."""
    needle = name.strip()
    hits = team_summaries(
        " WHERE t.team_id = :n OR lower(t.espn_name) = lower(:n) OR lower(t.torvik_name) = lower(:n)"
        " OR t.team_id IN (SELECT team_id FROM team_crosswalk WHERE lower(source_name) = lower(:n))",
        {"n": needle},
    )
    if not hits:
        raise HTTPException(status_code=404, detail=f"no team named '{name}'")
    return hits[0]


# Home/away columns of a game seen from one team's side.
TEAM_GAMES_SQL = """
SELECT g.game_id, g.game_date,
       CASE WHEN g.neutral_site = 1 THEN 'neutral'
            WHEN g.home_team_id = :id THEN 'home' ELSE 'away' END AS venue,
       o.espn_name AS opponent, o.team_id AS opponent_id,
       CASE WHEN g.home_team_id = :id THEN g.home_score ELSE g.away_score END AS points_for,
       CASE WHEN g.home_team_id = :id THEN g.away_score ELSE g.home_score END AS points_against
FROM games g
JOIN teams o ON o.team_id = CASE WHEN g.home_team_id = :id THEN g.away_team_id ELSE g.home_team_id END
WHERE (g.home_team_id = :id OR g.away_team_id = :id)
"""


def with_result(game: Dict[str, Any]) -> Dict[str, Any]:
    game["result"] = "W" if game["points_for"] > game["points_against"] else "L"
    game["margin"] = game["points_for"] - game["points_against"]
    return game


# ------------------------------------------------------------------ labels
# Short label for each ACC team, defined by us (see README): how its record compares with
# its rating (efficiency-margin rank vs. winning-percentage rank among the 18 ACC teams) and
# how hard its schedule has been (average opponent Barthag, hardest six vs. easiest six).
RANK_GAP = 4


def competition_rank(values: Dict[str, float], best_is_high: bool = True) -> Dict[str, int]:
    return {k: 1 + sum((v2 > v) if best_is_high else (v2 < v) for v2 in values.values())
            for k, v in values.items()}


def acc_labels() -> Dict[str, Optional[str]]:
    rows = team_summaries(" WHERE t.is_acc = 1")
    usable = [r for r in rows if r["win_pct"] is not None and r["efficiency_margin"] is not None]
    record_rank = competition_rank({r["team_id"]: r["win_pct"] for r in usable})
    rating_rank = competition_rank({r["team_id"]: r["efficiency_margin"] for r in usable})
    sched = [r for r in usable if r["avg_opponent_barthag"] is not None]
    sched_rank = competition_rank({r["team_id"]: r["avg_opponent_barthag"] for r in sched})
    labels: Dict[str, Optional[str]] = {r["team_id"]: None for r in rows}
    for r in usable:
        tid = r["team_id"]
        gap = rating_rank[tid] - record_rank[tid]  # positive: record ranks better than rating
        if gap >= RANK_GAP:
            first = "Record ahead of rating"
        elif gap <= -RANK_GAP:
            first = "Rating ahead of record"
        else:
            first = "Record fits rating"
        if tid in sched_rank and sched_rank[tid] <= 6:
            second = "tough schedule"
        elif tid in sched_rank and sched_rank[tid] > len(sched) - 6:
            second = "soft schedule"
        else:
            second = "average schedule"
        labels[tid] = f"{first}, {second}"
    return labels


# Home/away columns of a game seen from one team's side.
TEAM_GAMES_SQL = """
SELECT g.game_id, g.game_date,
       CASE WHEN g.neutral_site = 1 THEN 'neutral'
            WHEN g.home_team_id = :id THEN 'home' ELSE 'away' END AS venue,
       o.espn_name AS opponent, o.team_id AS opponent_id,
       CASE WHEN g.home_team_id = :id THEN g.home_score ELSE g.away_score END AS points_for,
       CASE WHEN g.home_team_id = :id THEN g.away_score ELSE g.home_score END AS points_against
FROM games g
JOIN teams o ON o.team_id = CASE WHEN g.home_team_id = :id THEN g.away_team_id ELSE g.home_team_id END
WHERE (g.home_team_id = :id OR g.away_team_id = :id)
"""


def with_result(game: Dict[str, Any]) -> Dict[str, Any]:
    game["result"] = "W" if game["points_for"] > game["points_against"] else "L"
    game["margin"] = game["points_for"] - game["points_against"]
    return game


# ------------------------------------------------------------------ routes
@app.get("/teams", tags=["ACC"])
def list_teams():
    """The 18 ACC teams: record, efficiency margin (newest Torvik snapshot), average opponent
    Barthag so far, and a short label (record vs. rating, plus schedule difficulty)."""
    labels = acc_labels()
    rows = team_summaries(" WHERE t.is_acc = 1")
    for row in rows:
        row["label"] = labels[row["team_id"]]
    return sorted(rows, key=lambda r: r["team"])


@app.get("/teams/{team}", tags=["ACC"])
def one_team(team: str):
    """One team (id, ESPN name or Torvik name, any case): its summary and last five games.
    An unknown team is a 404."""
    summary = find_team(team)
    summary["label"] = acc_labels().get(summary["team_id"])
    games = query(
        TEAM_GAMES_SQL + " ORDER BY g.game_date DESC, g.start_time_utc DESC, g.game_id DESC LIMIT 5",
        {"id": summary["team_id"]},
    )
    summary["last_five_games"] = [with_result(g) for g in games]
    return summary


@app.get("/games", tags=["ACC"])
def games_on(date: Optional[str] = Query(None, description="YYYY-MM-DD; leave out for every game")):
    """Every game on one Eastern date, with both teams and both scores. A malformed date is a 400."""
    if date is not None:
        try:
            datetime.strptime(date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="date must look like YYYY-MM-DD")
    rows = query(
        """
        SELECT g.game_id, g.game_date, h.espn_name AS home_team, a.espn_name AS away_team,
               g.home_score, g.away_score, g.neutral_site
        FROM games g
        JOIN teams h ON h.team_id = g.home_team_id
        JOIN teams a ON a.team_id = g.away_team_id
        WHERE (:date IS NULL OR g.game_date = :date)
        ORDER BY g.game_date, g.start_time_utc, g.game_id
        """,
        {"date": date},
    )
    for row in rows:
        row["neutral_site"] = bool(row["neutral_site"])
        row["winner"] = row["home_team"] if row["home_score"] > row["away_score"] else row["away_team"]
    body: Dict[str, Any] = {"date": date, "count": len(rows), "games": rows}
    if date is not None and not rows:
        span = query("SELECT MIN(game_date) AS first, MAX(game_date) AS last FROM games")[0]
        body["note"] = f"no games on {date}; the database covers {span['first']} to {span['last']}"
    return body


def log5(p_a: float, p_b: float) -> float:
    """Chance that A beats B when each has a Barthag win probability against an average team."""
    return (p_a - p_a * p_b) / (p_a + p_b - 2 * p_a * p_b)


@app.get("/matchup", tags=["ACC"])
def matchup(a: str = Query(..., description="first team"), b: str = Query(..., description="second team")):
    """Both teams' current ratings, the favorite (higher Barthag), and the gap between their
    efficiency margins. Unknown team: 404. Same team twice: 400."""
    team_a, team_b = find_team(a), find_team(b)
    if team_a["team_id"] == team_b["team_id"]:
        raise HTTPException(status_code=400, detail="a and b are the same team")
    meetings = query(
        TEAM_GAMES_SQL + " AND o.team_id = :other ORDER BY g.game_date",
        {"id": team_a["team_id"], "other": team_b["team_id"]},
    )
    body: Dict[str, Any] = {
        "a": team_a,
        "b": team_b,
        "favorite": None,
        "favorite_rule": "the team with the higher Barthag in the newest Torvik snapshot",
        "win_probability": None,
        "efficiency_margin_gap": None,
        "head_to_head": [with_result(g) for g in meetings],
    }
    if team_a["barthag"] is not None and team_b["barthag"] is not None:
        p = log5(team_a["barthag"], team_b["barthag"])
        favorite, prob = (team_a, p) if p >= 0.5 else (team_b, 1 - p)
        body["favorite"] = favorite["team"]
        body["win_probability"] = round(prob, 3)  # log5 on the two Barthags
        body["efficiency_margin_gap"] = round(abs(team_a["efficiency_margin"] - team_b["efficiency_margin"]), 1)
    else:
        body["note"] = "at least one team has no Torvik rating"
    return body


LEADER_STATS = ("points", "rebounds", "assists", "steals", "blocks")

# One fixed query for all five stats: the stat arrives as a placeholder, and a CASE picks the
# column, so no request text is ever part of the SQL.
LEADERS_SQL = """
SELECT p.player_name AS player, t.espn_name AS team, COUNT(*) AS games,
       SUM(CASE :stat WHEN 'points'   THEN p.points
                      WHEN 'rebounds' THEN p.rebounds
                      WHEN 'assists'  THEN p.assists
                      WHEN 'steals'   THEN p.steals
                      WHEN 'blocks'   THEN p.blocks END) AS total
FROM player_games p
JOIN teams t ON t.team_id = p.team_id
WHERE t.is_acc = 1
GROUP BY p.player_id, p.team_id
HAVING COUNT(*) >= :min_games
ORDER BY 1.0 * total / COUNT(*) DESC, total DESC, player
LIMIT :limit
"""


@app.get("/leaders", tags=["ACC"])
def leaders(
    stat: str = Query(..., description="points, rebounds, assists, steals or blocks"),
    limit: int = Query(10, ge=1, le=50),
    min_games: int = Query(5, ge=1, description="players with fewer games are left out"),
):
    """ACC players ranked by the stat per game played. Any other stat value is a 400."""
    if stat not in LEADER_STATS:
        raise HTTPException(status_code=400, detail=f"stat must be one of {list(LEADER_STATS)}")
    rows = query(LEADERS_SQL, {"stat": stat, "min_games": min_games, "limit": limit})
    top = [
        {"rank": i + 1, "player": r["player"], "team": r["team"], "games": r["games"],
         "total": r["total"], "per_game": round(r["total"] / r["games"], 1)}
        for i, r in enumerate(rows)
    ]
    return {"stat": stat, "per": "game played", "min_games": min_games, "leaders": top}


# Class demo routes: /, /time, /uva
app.include_router(demo_router)
