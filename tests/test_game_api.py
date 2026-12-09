"""Prediction game API (app/routers/game.py) on the fixture database.

Players sign in with tokens signed by a test secret (the API accepts HS256 only when
SUPABASE_JWT_SECRET is set). Two future races (season 2099) are added for picks that are still
open; the fixture's 2023 R1 (race 4: podium 1-3-2, pole 1) is the finished race. Everything this
module adds is removed afterwards.
"""

import dataclasses
import time
import uuid
from datetime import date, datetime

import jwt
import pytest
from sqlalchemy import create_engine, text

SECRET = "test-secret-for-the-prediction-game"
OPEN_RACE, JOKER_RACE, DONE_RACE = 9301, 9302, 4


@pytest.fixture(scope="module")
def game(api_client, fixture_db_url):
    import app.auth
    from app.settings import settings

    engine = create_engine(fixture_db_url)
    with engine.begin() as conn:
        for rid, rnd in ((OPEN_RACE, 1), (JOKER_RACE, 2)):
            conn.execute(text("""INSERT INTO races (id, track_id, season_year, round_number, race_date, weekend_format)
                                 VALUES (:i, 2, 2099, :n, :d, 'conventional')"""),
                         {"i": rid, "n": rnd, "d": date(2099, 6, rnd)})
        # the model's frozen pre-qualifying chances for the finished race: its AI podium is 1-2-3
        for driver, win, podium in ((1, 0.50, 0.90), (2, 0.30, 0.70), (3, 0.12, 0.15), (4, 0.08, 0.25)):
            conn.execute(text("""INSERT INTO winner_prediction_live (race_id, stage, model_version, driver_id, rank,
                                     p_win, p_podium, confidence_level)
                                 VALUES (:r, 'pre_qualifying', 'test', :d, :d, :w, :p, 'test')"""),
                         {"r": DONE_RACE, "d": driver, "w": win, "p": podium})
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(app.auth, "settings", dataclasses.replace(settings, supabase_jwt_secret=SECRET))
        yield engine
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM league_members"))
        conn.execute(text("DELETE FROM leagues"))
        conn.execute(text("DELETE FROM race_picks"))
        conn.execute(text("DELETE FROM players"))
        conn.execute(text("DELETE FROM race_schedule WHERE race_id IN (:a, :b)"), {"a": OPEN_RACE, "b": JOKER_RACE})
        conn.execute(text("DELETE FROM winner_prediction_live WHERE model_version = 'test'"))
        conn.execute(text("DELETE FROM races WHERE id IN (:a, :b)"), {"a": OPEN_RACE, "b": JOKER_RACE})
    engine.dispose()


def player(name="Ann", secret=SECRET, ttl=600):
    user = str(uuid.uuid4())
    claims = {"sub": user, "aud": "authenticated", "exp": int(time.time()) + ttl,
              "email": f"{name.lower()}@example.com", "user_metadata": {"full_name": name}}
    return user, {"Authorization": "Bearer " + jwt.encode(claims, secret, algorithm="HS256")}


PICK = {"p1": 1, "p2": 2, "p3": 3, "pole": 1, "safety_car": True}


def test_sign_in_is_needed_and_checked(api_client, game):
    url = f"/game/race/{OPEN_RACE}/pick"
    assert api_client.put(url, json=PICK).status_code == 401
    assert api_client.put(url, json=PICK, headers=player(secret="someone-elses-secret-thirty-two-bytes")[1]).status_code == 401
    assert api_client.put(url, json=PICK, headers=player(ttl=-120)[1]).status_code == 401
    assert api_client.put(url, json=PICK, headers={"Authorization": "Bearer nonsense"}).status_code == 401


def test_open_race_page_and_calendar(api_client, game):
    cal = api_client.get("/game/calendar", params={"season": 2099}).json()
    assert [r["race_id"] for r in cal["races"]] == [OPEN_RACE, JOKER_RACE]
    assert cal["next_race_id"] == OPEN_RACE and not cal["races"][0]["locked"]
    assert cal["races"][0]["locks_at"] == "2099-05-31T00:00:00Z"        # no calendar time: the day before

    page = api_client.get(f"/game/race/{OPEN_RACE}").json()
    # no entries yet for the future race: the latest raced line-up (race 4)
    assert sorted(d["driver_id"] for d in page["lineup"]) == [1, 2, 3, 4]
    assert page["locked"] is False and page["crowd"] is None and page["ai"] is None and page["my_pick"] is None


def test_picks_are_checked_saved_and_locked(api_client, game):
    _, ann = player("Ann")
    url = f"/game/race/{OPEN_RACE}/pick"
    assert api_client.put(url, json={**PICK, "p3": 1}, headers=ann).status_code == 422          # twice
    assert api_client.put(url, json={**PICK, "p3": 5}, headers=ann).status_code == 422          # not racing
    assert api_client.put(url, json={**PICK, "pole": 5}, headers=ann).status_code == 422
    assert api_client.put(url, json=PICK, headers=ann).status_code == 200
    assert api_client.put(url, json={**PICK, "p1": 4}, headers=ann).status_code == 200          # changed
    page = api_client.get(f"/game/race/{OPEN_RACE}", headers=ann).json()
    assert page["my_pick"] == {**PICK, "p1": 4, "joker": False} and page["jokers_left"] == 1

    with game.begin() as conn:      # qualifying starts: picks lock
        conn.execute(text("INSERT INTO race_schedule (race_id, session_type, start_utc) VALUES (:r, 'Q', :t)"),
                     {"r": OPEN_RACE, "t": datetime(2020, 1, 1)})
    assert api_client.put(url, json=PICK, headers=ann).status_code == 409
    page = api_client.get(f"/game/race/{OPEN_RACE}").json()
    assert page["locked"] is True and page["locks_at"] == "2020-01-01T00:00:00Z"
    assert page["crowd"]["players"] == 1 and page["my_pick"] is None                         # signed out


def test_one_joker_a_season(api_client, game):
    with game.begin() as conn:
        conn.execute(text("DELETE FROM race_schedule WHERE race_id = :r"), {"r": OPEN_RACE})
    _, bob = player("Bob")
    assert api_client.put(f"/game/race/{OPEN_RACE}/pick", json={**PICK, "joker": True}, headers=bob).status_code == 200
    assert api_client.put(f"/game/race/{OPEN_RACE}/pick", json={**PICK, "joker": True}, headers=bob).status_code == 200
    second = api_client.put(f"/game/race/{JOKER_RACE}/pick", json={**PICK, "joker": True}, headers=bob)
    assert second.status_code == 422 and "joker" in second.json()["detail"]
    assert api_client.get(f"/game/race/{JOKER_RACE}", headers=bob).json()["jokers_left"] == 0


def scored_player(game, api_client, name):
    """A player with a pick on the finished race: 1-3-2 (perfect), pole 1."""
    user, headers = player(name)
    assert api_client.get("/game/me", params={"season": 2023}, headers=headers).status_code == 200   # registers
    with game.begin() as conn:
        conn.execute(text("""INSERT INTO race_picks (user_id, race_id, p1, p2, p3, pole)
                             VALUES (CAST(:u AS uuid), :r, 1, 3, 2, 1)"""), {"u": user, "r": DONE_RACE})
    return user, headers


def test_a_finished_race_is_scored_against_the_ai(api_client, game):
    _, cat = scored_player(game, api_client, "Cat")
    me = api_client.get("/game/me", params={"season": 2023}, headers=cat).json()
    # perfect podium 30 + 10, pole 5, bold call on driver 3 (15% podium chance) 3; Safety Car unknown
    assert me["points"] == 48 and me["player"]["display_name"] == "Cat"
    race = me["races"][0]
    assert race["score"]["perfect"] and race["score"]["bold_calls"] == [3] and race["score"]["safety_car_right"] is None
    assert race["ai_podium_points"] == 20                                    # AI 1-2-3: 10 + 5 + 5
    assert set(me["badges"]) >= {"first_pick", "winner", "perfect", "bold", "beat_ai"}

    page = api_client.get(f"/game/race/{DONE_RACE}", headers=cat).json()
    assert page["locked"] and page["result"] == {"podium": [1, 3, 2], "pole": 1, "safety_car": None}
    assert page["ai"]["pick"]["p1"] == 1 and page["ai"]["score"]["podium_points"] == 20
    assert page["my_score"]["total"] == 48 and page["crowd"]["players"] >= 1

    wrapped = api_client.get("/game/me/wrapped", params={"season": 2023}, headers=cat).json()
    assert wrapped["points"] == 48 and wrapped["favourite_driver"]["name"] in {"Driver A", "Driver B", "Driver C"}
    assert wrapped["vs_ai"] == {"races": 1, "won": 1, "drawn": 0, "you": 30, "ai": 20}


def test_leagues_invite_join_and_table(api_client, game):
    _, dan = scored_player(game, api_client, "Dan")
    made = api_client.post("/game/leagues", json={"name": "  Sunday   Club ", "season": 2023}, headers=dan).json()
    assert made["name"] == "Sunday Club" and len(made["invite_code"]) == 8
    code = made["invite_code"]
    invite = api_client.get(f"/game/invite/{code.lower()}").json()
    assert invite["owner"] == "Dan" and invite["members"] == 1 and invite["max_members"] == 6
    assert api_client.get("/game/invite/NOPE1234").status_code == 404

    friends = [player(f"Friend{i}") for i in range(6)]
    for _, headers in friends[:5]:
        assert api_client.post("/game/leagues/join", json={"code": code}, headers=headers).json()["joined"] is True
    assert api_client.post("/game/leagues/join", json={"code": code}, headers=friends[0][1]).json()["joined"] is False
    full = api_client.post("/game/leagues/join", json={"code": code}, headers=friends[5][1])
    assert full.status_code == 409                                           # you + 5 friends
    assert api_client.get(f"/game/leagues/{made['id']}", headers=friends[5][1]).status_code == 403

    league = api_client.get(f"/game/leagues/{made['id']}", params={"race_id": DONE_RACE}, headers=dan).json()
    assert len(league["table"]) == 6 and league["table"][0]["name"] == "Dan" and league["table"][0]["you"]
    assert league["table"][0]["points"] == 48 and league["ai"] == {"podium_points": 20, "races": 1}
    view = league["race"]
    assert view["race_id"] == DONE_RACE and view["locked"] and view["players"][0]["pick"]["p2"] == 3
    assert {"1", "2", "3"} <= set(view["names"])

    # the owner leaves: the next to have joined owns it now
    assert api_client.delete(f"/game/leagues/{made['id']}/membership", headers=dan).json()["left"]
    assert api_client.get(f"/game/leagues/{made['id']}", headers=friends[0][1]).json()["owner"] is True


def test_friends_picks_stay_hidden_until_the_race_locks(api_client, game):
    _, eve = player("Eve")
    _, fay = player("Fay")
    made = api_client.post("/game/leagues", json={"name": "Future", "season": 2099}, headers=eve).json()
    api_client.post("/game/leagues/join", json={"code": made["invite_code"]}, headers=fay)
    api_client.put(f"/game/race/{JOKER_RACE}/pick", json=PICK, headers=eve)
    api_client.put(f"/game/race/{JOKER_RACE}/pick", json={**PICK, "p1": 4}, headers=fay)
    view = api_client.get(f"/game/leagues/{made['id']}", params={"race_id": JOKER_RACE}, headers=eve).json()["race"]
    rows = {r["name"]: r for r in view["players"]}
    assert view["locked"] is False and view["ai"] is None
    assert rows["Eve"]["pick"]["p1"] == 1 and rows["Fay"]["picked"] is True and rows["Fay"]["pick"] is None


def test_league_limit(api_client, game):
    _, gil = player("Gil")
    for i in range(10):
        assert api_client.post("/game/leagues", json={"name": f"L{i}", "season": 2099}, headers=gil).status_code == 200
    assert api_client.post("/game/leagues", json={"name": "One more", "season": 2099}, headers=gil).status_code == 422


def test_rename_and_delete_account(api_client, game):
    hal_id, hal = scored_player(game, api_client, "Hal")
    _, ivy = player("Ivy")
    assert api_client.patch("/game/me", json={"display_name": "  Hal   the  Great "}, headers=hal).json() == \
        {"display_name": "Hal the Great"}
    assert api_client.patch("/game/me", json={"display_name": "   "}, headers=hal).status_code == 422
    made = api_client.post("/game/leagues", json={"name": "Hal's", "season": 2023}, headers=hal).json()
    api_client.post("/game/leagues/join", json={"code": made["invite_code"]}, headers=ivy)

    assert api_client.delete("/game/me", headers=hal).json() == {"deleted": True, "sign_in_deleted": False}
    with game.connect() as conn:
        left = conn.execute(text("""SELECT (SELECT COUNT(*) FROM race_picks WHERE user_id = CAST(:u AS uuid)),
                                           (SELECT COUNT(*) FROM players WHERE user_id = CAST(:u AS uuid))"""),
                            {"u": hal_id}).one()
    assert tuple(left) == (0, 0)
    league = api_client.get(f"/game/leagues/{made['id']}", headers=ivy).json()
    assert league["owner"] is True and [t["name"] for t in league["table"]] == ["Ivy"]


def test_sign_in_removed_with_the_service_key(monkeypatch):
    import app.auth
    from app.settings import settings

    calls = []

    class Answer:
        status_code = 204

    def fake_delete(url, headers, timeout):
        calls.append((url, headers["apikey"]))
        return Answer()

    import requests
    monkeypatch.setattr(requests, "delete", fake_delete)
    monkeypatch.setattr(app.auth, "settings", dataclasses.replace(settings, supabase_url="https://x.supabase.co",
                                                                  supabase_service_key="service"))
    assert app.auth.delete_sign_in("abc") is True
    assert calls == [("https://x.supabase.co/auth/v1/admin/users/abc", "service")]
    monkeypatch.setattr(app.auth, "settings", dataclasses.replace(settings, supabase_service_key=""))
    assert app.auth.delete_sign_in("abc") is False
