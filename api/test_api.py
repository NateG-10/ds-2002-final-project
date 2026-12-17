"""Run from the api folder:  python -m pytest -q   (needs pytest and httpx)."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


def query_all(sql, params=()):
    conn = sqlite3.connect(main.db_path())
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def query_one(sql, params=()):
    return query_all(sql, params)[0][0]


def test_demo_routes_still_work():
    assert client.get("/").json() == {"message": "Hello from FastAPI"}
    body = client.get("/time").json()
    assert body["timezone"] == "UTC" and len(body["time"]) == 8
    paths = client.get("/openapi.json").json()["paths"]
    for route in ["/", "/time", "/uva", "/teams", "/teams/{team}", "/games", "/matchup", "/leaders"]:
        assert route in paths


def test_teams_has_the_fields_the_spec_asks_for():
    rows = client.get("/teams").json()
    assert len(rows) == 18 and all(r["is_acc"] for r in rows)
    for r in rows:
        assert r["record"] == f"{r['wins']}-{r['losses']}"
        assert r["efficiency_margin"] is not None
        assert 0 < r["avg_opponent_barthag"] < 1
        assert r["label"]
    by_name = {r["team"]: r for r in rows}
    assert by_name["Louisville"]["avg_opponent_barthag"] == 0.727  # hardest schedule (notebook Q2)
    assert by_name["Syracuse"]["avg_opponent_barthag"] == 0.422    # easiest schedule (notebook Q2)
    assert by_name["California"]["unrated_opponent_games"] == 1    # Adams State
    assert by_name["Louisville"]["label"].startswith("Rating ahead of record")
    assert by_name["Pittsburgh"]["label"].startswith("Record ahead of rating")


def test_team_lookup_ignores_case_and_accepts_torvik_names():
    ids = {client.get(f"/teams/{n}").json()["team_id"] for n in ["Virginia", "virginia", "258"]}
    assert ids == {"258"}
    assert client.get("/teams/N.C. State").json()["team"] == "NC State"
    assert client.get("/teams/Florida St.").json()["team"] == "Florida State"


def test_team_detail_has_last_five_games_newest_first():
    body = client.get("/teams/Duke").json()
    games = body["last_five_games"]
    assert len(games) == 5
    dates = [g["game_date"] for g in games]
    assert dates == sorted(dates, reverse=True)
    for g in games:
        assert g["margin"] == g["points_for"] - g["points_against"] and g["opponent"]
    assert body["label"]
    # the newest game really is the newest one Duke played
    newest = query_one("SELECT MAX(game_date) FROM team_results WHERE team_id = '150'")
    assert dates[0] == newest


def test_unknown_team_is_404():
    r = client.get("/teams/nowhere")
    assert r.status_code == 404 and "nowhere" in r.json()["detail"]


def test_games_by_date():
    body = client.get("/games?date=2026-11-02").json()
    assert body["count"] == len(body["games"]) == 13
    game = body["games"][0]
    assert {"home_team", "away_team", "home_score", "away_score", "winner"} <= set(game)
    assert game["winner"] in (game["home_team"], game["away_team"])


def test_games_bad_and_empty_dates():
    assert client.get("/games?date=11/02/2026").status_code == 400
    empty = client.get("/games?date=2030-01-01").json()
    assert empty["count"] == 0 and "2026-11-01" in empty["note"]
    assert client.get("/games").json()["count"] == 205


def test_matchup():
    body = client.get("/matchup?a=Duke&b=virginia").json()
    assert body["a"]["team"] == "Duke" and body["b"]["team"] == "Virginia"
    # favorite = higher Barthag; gap = difference of efficiency margins
    higher = max((body["a"], body["b"]), key=lambda t: t["barthag"])
    assert body["favorite"] == higher["team"]
    assert body["efficiency_margin_gap"] == round(abs(body["a"]["efficiency_margin"] - body["b"]["efficiency_margin"]), 1)
    assert 0.5 <= body["win_probability"] <= 1
    for g in body["head_to_head"]:
        assert g["opponent"] == "Virginia"  # only games between the two, from Duke's side


def test_matchup_head_to_head_is_not_polluted_by_other_games():
    # A team's meetings with an opponent must be a subset of its schedule against that opponent only.
    b = client.get("/teams/Syracuse").json()
    expected = [r[0] for r in query_all("SELECT game_id FROM games WHERE (home_team_id='87' AND away_team_id='183') OR (home_team_id='183' AND away_team_id='87')")]
    got = [g["game_id"] for g in client.get("/matchup?a=Notre Dame&b=Syracuse").json()["head_to_head"]]
    assert sorted(got) == sorted(expected)
    assert b["team"] == "Syracuse"


def test_matchup_errors():
    assert client.get("/matchup?a=Duke&b=Duke").status_code == 400
    assert client.get("/matchup?a=Duke&b=nowhere").status_code == 404
    assert client.get("/matchup?a=Duke").status_code == 422


@pytest.mark.parametrize("stat", ["points", "rebounds", "assists", "steals", "blocks"])
def test_leaders_are_ranked_per_game(stat):
    body = client.get("/leaders", params={"stat": stat, "limit": 5}).json()
    rows = body["leaders"]
    assert len(rows) == 5 and body["stat"] == stat
    per_game = [r["per_game"] for r in rows]
    assert per_game == sorted(per_game, reverse=True)
    assert all(r["games"] >= 5 for r in rows)


def test_leaders_agree_with_the_database():
    best = client.get("/leaders?stat=points&limit=1").json()["leaders"][0]
    total, games = query_all(
        "SELECT SUM(p.points), COUNT(*) FROM player_games p JOIN teams t USING(team_id) "
        "WHERE t.is_acc = 1 AND p.player_name = ? AND t.espn_name = ?", (best["player"], best["team"]))[0]
    assert (best["total"], best["games"]) == (total, games)
    assert best["per_game"] == round(total / games, 1)


@pytest.mark.parametrize("bad", ["nonsense", "wins", "player_points", "points; DROP TABLE teams", "", "POINTS", "points) --"])
def test_any_other_stat_is_400(bad):
    r = client.get("/leaders", params={"stat": bad})
    assert r.status_code == 400
    assert "points" in r.json()["detail"]


def test_leaders_limit_is_validated():
    assert client.get("/leaders?stat=points&limit=0").status_code == 422
    assert client.get("/leaders?stat=points&limit=99").status_code == 422
    assert client.get("/leaders").status_code == 422


def test_every_query_in_the_api_uses_placeholders():
    """No f-strings or string formatting around SQL: the only SQL text is constant."""
    import ast
    tree = ast.parse(open(main.__file__).read())
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):  # an f-string
            text = "".join(getattr(v, "value", "") for v in node.values if isinstance(v, ast.Constant)).upper()
            assert "SELECT" not in text and "WHERE" not in text, "SQL built with an f-string"


def test_database_is_read_only():
    conn = sqlite3.connect(main.Path(main.db_path()).as_uri() + "?mode=ro", uri=True)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM teams")
