"""Prediction game: signed-in players pick each race's podium (plus pole and Safety Car), lock it
when qualifying starts, and compare with up to five friends in a league, against the AI.

Scoring rules: prediction_game_v1. Tables: migration_prediction_game_v1.sql (created here on first
use). Signed-in requests are never saved by the response cache (app/response_cache.py), and
other players' picks are only shown once the race is locked.
"""

from __future__ import annotations

import secrets
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path as FilePath

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.auth import Player, current_player, delete_sign_in, optional_player
from app.database import get_db
from prediction_game_v1 import (
    JOKERS_PER_SEASON,
    Outcome,
    Pick,
    RaceRecord,
    ai_pick,
    badges,
    crowd,
    score_pick,
    wrapped,
)

router = APIRouter(prefix="/game", tags=["prediction game"])

MAX_MEMBERS = 6            # you and five friends
MAX_LEAGUES = 10           # leagues a player can be in
INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"     # no 0/O or 1/I
MIGRATION = FilePath(__file__).resolve().parents[2] / "migration_prediction_game_v1.sql"

_schema_ready = False
_schema_lock = threading.Lock()


def _ensure_schema(db: Session) -> None:
    global _schema_ready
    with _schema_lock:
        if not _schema_ready:
            db.execute(text(MIGRATION.read_text()))
            db.commit()
            _schema_ready = True


def game_db(db: Session = Depends(get_db)) -> Session:
    _ensure_schema(db)
    return db


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")


def _register(db: Session, player: Player) -> None:
    db.execute(text("""
        INSERT INTO players (user_id, display_name) VALUES (CAST(:u AS uuid), :n)
        ON CONFLICT (user_id) DO UPDATE SET last_seen = now()
    """), {"u": player.user_id, "n": player.display_name})


def signed_in(player: Player = Depends(current_player), db: Session = Depends(game_db)) -> Player:
    _register(db, player)
    db.commit()
    name = db.execute(text("SELECT display_name FROM players WHERE user_id = CAST(:u AS uuid)"),
                      {"u": player.user_id}).scalar()
    return Player(player.user_id, name or player.display_name)


# --- races ---------------------------------------------------------------------------------

def lock_time(db: Session, race_id: int, race_date: date) -> datetime:
    """Grand Prix qualifying start (UTC) from the calendar; without it, 00:00 UTC the day before
    race day (before any qualifying on the calendar)."""
    start = db.execute(text("SELECT start_utc FROM race_schedule WHERE race_id = :r AND session_type = 'Q'"),
                       {"r": race_id}).scalar()
    if start is not None:
        return start
    return datetime(race_date.year, race_date.month, race_date.day) - timedelta(days=1)


def _race(db: Session, race_id: int) -> dict:
    row = db.execute(text("""
        SELECT r.id, r.season_year, r.round_number, r.race_date, r.safety_car_periods, t.name AS track
        FROM races r JOIN tracks t ON t.id = r.track_id WHERE r.id = :r
    """), {"r": race_id}).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Race not found")
    return dict(row)


def lineup(db: Session, race: dict) -> list[dict]:
    """Drivers to pick from: this race's entries once they are loaded, else the latest earlier
    race's of the season (or, for a season's first race, the previous season's last)."""
    sql = """
        SELECT d.id AS driver_id, d.name, re.car_number, tm.name AS team, tm.color_hex
        FROM race_entries re JOIN drivers d ON d.id = re.driver_id LEFT JOIN teams tm ON tm.id = re.team_id
        WHERE re.race_id = :r AND COALESCE(re.role, 'race_driver') = 'race_driver'
        ORDER BY tm.name, d.name"""
    rows = [dict(r) for r in db.execute(text(sql), {"r": race["id"]}).mappings()]
    if len(rows) >= 15:
        return rows
    previous = db.execute(text("""
        SELECT r.id FROM races r WHERE EXISTS (SELECT 1 FROM race_results rr JOIN sessions s ON s.id = rr.session_id
                                              WHERE s.race_id = r.id AND s.session_type = 'R')
          AND (r.season_year, r.round_number) < (:y, :n)
        ORDER BY r.season_year DESC, r.round_number DESC LIMIT 1
    """), {"y": race["season_year"], "n": race["round_number"]}).scalar()
    if previous is None:
        return rows
    return [dict(r) for r in db.execute(text(sql.replace("re.race_id = :r", "re.race_id = :p")), {"p": previous}).mappings()]


def outcome(db: Session, race: dict) -> Outcome | None:
    """The race's podium, pole and Safety Car once the results are in; None before."""
    podium = [int(d) for (d,) in db.execute(text("""
        SELECT re.driver_id FROM race_results rr JOIN sessions s ON s.id = rr.session_id AND s.session_type = 'R'
        JOIN race_entries re ON re.id = rr.race_entry_id
        WHERE s.race_id = :r AND rr.finishing_position BETWEEN 1 AND 3 ORDER BY rr.finishing_position
    """), {"r": race["id"]})]
    if not podium:
        return None
    pole = db.execute(text("""
        SELECT re.driver_id FROM qualifying_results q JOIN sessions s ON s.id = q.session_id AND s.session_type = 'Q'
        JOIN race_entries re ON re.id = q.race_entry_id WHERE s.race_id = :r AND q.final_position = 1 LIMIT 1
    """), {"r": race["id"]}).scalar()
    sc = race.get("safety_car_periods")
    return Outcome(tuple(podium), None if pole is None else int(pole), None if sc is None else sc > 0)


def model_chances(db: Session, race_id: int) -> tuple[dict[int, float], dict[int, float]]:
    """(win chance, podium chance) per driver from the model's frozen pre-qualifying prediction."""
    rows = db.execute(text("""
        SELECT driver_id, p_win, p_podium FROM winner_prediction_live
        WHERE race_id = :r AND stage = 'pre_qualifying'
          AND frozen_at = (SELECT MAX(frozen_at) FROM winner_prediction_live WHERE race_id = :r AND stage = 'pre_qualifying')
    """), {"r": race_id}).all() if _has_table(db, "winner_prediction_live") else []
    return ({int(d): float(w) for d, w, _ in rows}, {int(d): float(p) for d, _, p in rows})


def _has_table(db: Session, name: str) -> bool:
    return bool(db.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": name}).scalar())


def _pick_of(row) -> Pick:
    return Pick(int(row["p1"]), int(row["p2"]), int(row["p3"]), None if row["pole"] is None else int(row["pole"]),
                row["safety_car"], bool(row["joker"]))


def _pick_json(pick: Pick | None) -> dict | None:
    if pick is None:
        return None
    return {"p1": pick.p1, "p2": pick.p2, "p3": pick.p3, "pole": pick.pole, "safety_car": pick.safety_car,
            "joker": pick.joker}


def _my_pick(db: Session, user_id: str, race_id: int) -> Pick | None:
    row = db.execute(text("SELECT * FROM race_picks WHERE user_id = CAST(:u AS uuid) AND race_id = :r"),
                     {"u": user_id, "r": race_id}).mappings().first()
    return _pick_of(row) if row else None


@router.get("/calendar")
def calendar(season: int = Query(..., ge=2023, le=2100), db: Session = Depends(game_db)):
    """The season's races with when picks lock and whether results are in."""
    races = db.execute(text("""
        SELECT r.id, r.round_number, r.race_date, t.name AS track,
               EXISTS (SELECT 1 FROM race_results rr JOIN sessions s ON s.id = rr.session_id
                       WHERE s.race_id = r.id AND s.session_type = 'R') AS has_results
        FROM races r JOIN tracks t ON t.id = r.track_id WHERE r.season_year = :y ORDER BY r.round_number
    """), {"y": season}).mappings().all()
    now = _now()
    out = []
    for r in races:
        lock = lock_time(db, r["id"], r["race_date"])
        out.append({"race_id": r["id"], "round": r["round_number"], "track": r["track"], "race_date": str(r["race_date"]),
                    "locks_at": _iso(lock), "locked": now >= lock, "has_results": r["has_results"]})
    nxt = next((r for r in out if not r["has_results"]), None)
    return {"season": season, "next_race_id": nxt["race_id"] if nxt else None, "races": out}


@router.get("/race/{race_id}")
def race_game(race_id: int = Path(..., ge=1), player: Player | None = Depends(optional_player),
              db: Session = Depends(game_db)):
    """Everything the pick page needs. Other players' picks (the crowd) and the AI's are shown once
    the race is locked."""
    race = _race(db, race_id)
    lock = lock_time(db, race_id, race["race_date"])
    locked = _now() >= lock
    result = outcome(db, race)
    win, podium_chance = model_chances(db, race_id)
    ai = ai_pick(win) if locked else None
    body = {
        "race_id": race_id, "season": race["season_year"], "round": race["round_number"], "track": race["track"],
        "race_date": str(race["race_date"]), "locks_at": _iso(lock), "locked": locked,
        "lineup": lineup(db, race),
        "result": None if result is None else {"podium": list(result.podium), "pole": result.pole,
                                               "safety_car": result.safety_car},
        "ai": None if ai is None else {"pick": _pick_json(ai),
                                       "score": score_pick(ai, result).as_dict() if result else None},
        "crowd": None, "my_pick": None, "my_score": None,
        "jokers_left": None,
    }
    if locked:
        picks = [_pick_of(r) for r in db.execute(text("SELECT * FROM race_picks WHERE race_id = :r"),
                                                 {"r": race_id}).mappings()]
        body["crowd"] = crowd(picks) if picks else {"players": 0, "drivers": []}
    if player is not None:
        _register(db, player)
        db.commit()
        mine = _my_pick(db, player.user_id, race_id)
        body["my_pick"] = _pick_json(mine)
        if mine and result:
            body["my_score"] = score_pick(mine, result, podium_chance).as_dict()
        body["jokers_left"] = JOKERS_PER_SEASON - _jokers_used(db, player.user_id, race["season_year"], race_id)
    return body


def _jokers_used(db: Session, user_id: str, season: int, except_race: int | None = None) -> int:
    return int(db.execute(text("""
        SELECT COUNT(*) FROM race_picks p JOIN races r ON r.id = p.race_id
        WHERE p.user_id = CAST(:u AS uuid) AND r.season_year = :y AND p.joker AND p.race_id <> COALESCE(:x, -1)
    """), {"u": user_id, "y": season, "x": except_race}).scalar())


class PickIn(BaseModel):
    p1: int
    p2: int
    p3: int
    pole: int | None = None
    safety_car: bool | None = None
    joker: bool = False


@router.put("/race/{race_id}/pick")
def save_pick(body: PickIn, race_id: int = Path(..., ge=1), player: Player = Depends(signed_in),
              db: Session = Depends(game_db)):
    race = _race(db, race_id)
    if _now() >= lock_time(db, race_id, race["race_date"]):
        raise HTTPException(status_code=409, detail="Picks for this race are locked")
    ids = {d["driver_id"] for d in lineup(db, race)}
    podium = [body.p1, body.p2, body.p3]
    if len(set(podium)) != 3:
        raise HTTPException(status_code=422, detail="Pick three different drivers")
    if not ids or any(d not in ids for d in podium) or (body.pole is not None and body.pole not in ids):
        raise HTTPException(status_code=422, detail="Pick drivers from this race's line-up")
    if body.joker and _jokers_used(db, player.user_id, race["season_year"], race_id) >= JOKERS_PER_SEASON:
        raise HTTPException(status_code=422, detail="Your joker is already played this season")
    db.execute(text("""
        INSERT INTO race_picks (user_id, race_id, p1, p2, p3, pole, safety_car, joker, updated_at)
        VALUES (CAST(:u AS uuid), :r, :p1, :p2, :p3, :pole, :sc, :joker, now())
        ON CONFLICT (user_id, race_id) DO UPDATE SET p1 = EXCLUDED.p1, p2 = EXCLUDED.p2, p3 = EXCLUDED.p3,
            pole = EXCLUDED.pole, safety_car = EXCLUDED.safety_car, joker = EXCLUDED.joker, updated_at = now()
    """), {"u": player.user_id, "r": race_id, "p1": body.p1, "p2": body.p2, "p3": body.p3, "pole": body.pole,
           "sc": body.safety_car, "joker": body.joker})
    db.commit()
    return {"saved": True, "pick": body.model_dump()}


# --- a player's season ------------------------------------------------------------------------

def season_records(db: Session, user_id: str, season: int,
                   memo: dict | None = None) -> tuple[list[RaceRecord], list[dict]]:
    """(scored races, races picked but not scored yet) of a player's season. `memo` keeps each
    race's result and model chances for the request (a league reads them once, not per member)."""
    memo = {} if memo is None else memo
    rows = db.execute(text("""
        SELECT p.*, r.round_number, r.race_date, r.safety_car_periods, r.season_year, t.name AS track
        FROM race_picks p JOIN races r ON r.id = p.race_id JOIN tracks t ON t.id = r.track_id
        WHERE p.user_id = CAST(:u AS uuid) AND r.season_year = :y ORDER BY r.round_number
    """), {"u": user_id, "y": season}).mappings().all()
    scored, waiting = [], []
    for row in rows:
        race = {"id": row["race_id"], "season_year": row["season_year"], "round_number": row["round_number"],
                "safety_car_periods": row["safety_car_periods"]}
        if row["race_id"] not in memo:
            memo[row["race_id"]] = (outcome(db, race), model_chances(db, row["race_id"]))
        result, (win, chance) = memo[row["race_id"]]
        pick = _pick_of(row)
        if result is None:
            waiting.append({"race_id": row["race_id"], "round": row["round_number"], "track": row["track"],
                            "pick": _pick_json(pick)})
            continue
        ai = ai_pick(win)
        scored.append(RaceRecord(row["race_id"], row["round_number"], row["track"], pick, score_pick(pick, result, chance),
                                 score_pick(ai, result).podium if ai else None))
    return scored, waiting


def _names(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {int(i): n for i, n in db.execute(text("SELECT id, name FROM drivers WHERE id = ANY(:ids)"),
                                             {"ids": list(ids)})}


@router.get("/me")
def me(season: int = Query(..., ge=2023, le=2100), player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    scored, waiting = season_records(db, player.user_id, season)
    leagues = db.execute(text("""
        SELECT l.id, l.name, l.invite_code, l.owner_id = CAST(:u AS uuid) AS mine,
               (SELECT COUNT(*) FROM league_members m2 WHERE m2.league_id = l.id) AS members
        FROM leagues l JOIN league_members m ON m.league_id = l.id AND m.user_id = CAST(:u AS uuid)
        ORDER BY l.created_at
    """), {"u": player.user_id}).mappings().all()
    return {
        "player": {"user_id": player.user_id, "display_name": player.display_name},
        "season": season,
        "points": sum(r.score.total for r in scored),
        "races": [{"race_id": r.race_id, "round": r.round, "track": r.track, "pick": _pick_json(r.pick),
                   "score": r.score.as_dict(), "ai_podium_points": r.ai_podium_points} for r in scored],
        "waiting": waiting,
        "badges": badges(scored),
        "jokers_left": JOKERS_PER_SEASON - _jokers_used(db, player.user_id, season),
        "leagues": [dict(l) for l in leagues],
    }


class NameIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=40)


@router.patch("/me")
def rename(body: NameIn, player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    name = " ".join(body.display_name.split())
    if not name:
        raise HTTPException(status_code=422, detail="A name is needed")
    db.execute(text("UPDATE players SET display_name = :n WHERE user_id = CAST(:u AS uuid)"),
               {"n": name, "u": player.user_id})
    db.commit()
    return {"display_name": name}


@router.delete("/me")
def delete_me(player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    """Delete the player's picks and memberships; a league they own passes to its longest-standing
    member (or goes, if they were alone). The sign-in itself (email, Google link) is removed from
    Supabase Auth too when the API holds the project's service key (sign_in_deleted)."""
    for (league_id,) in db.execute(text("SELECT id FROM leagues WHERE owner_id = CAST(:u AS uuid)"),
                                   {"u": player.user_id}).all():
        heir = db.execute(text("""SELECT user_id::text FROM league_members WHERE league_id = :l
                                  AND user_id <> CAST(:u AS uuid) ORDER BY joined_at LIMIT 1"""),
                          {"l": league_id, "u": player.user_id}).scalar()
        if heir is not None:
            db.execute(text("UPDATE leagues SET owner_id = CAST(:h AS uuid) WHERE id = :l"), {"h": heir, "l": league_id})
    db.execute(text("DELETE FROM players WHERE user_id = CAST(:u AS uuid)"), {"u": player.user_id})
    db.commit()
    return {"deleted": True, "sign_in_deleted": delete_sign_in(player.user_id)}


@router.get("/me/wrapped")
def my_wrapped(season: int = Query(..., ge=2023, le=2100), player: Player = Depends(signed_in),
               db: Session = Depends(game_db)):
    scored, _ = season_records(db, player.user_id, season)
    body = wrapped(scored, {})
    if scored:
        fav = body["favourite_driver"]["driver_id"]
        body["favourite_driver"]["name"] = _names(db, {fav}).get(fav)
    body["player"] = player.display_name
    body["season"] = season
    return body


# --- leagues ---------------------------------------------------------------------------------

class LeagueIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    season: int = Field(ge=2023, le=2100)


class JoinIn(BaseModel):
    code: str = Field(min_length=4, max_length=12)


def _league_count(db: Session, user_id: str) -> int:
    return int(db.execute(text("SELECT COUNT(*) FROM league_members WHERE user_id = CAST(:u AS uuid)"),
                          {"u": user_id}).scalar())


@router.post("/leagues")
def create_league(body: LeagueIn, player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    if _league_count(db, player.user_id) >= MAX_LEAGUES:
        raise HTTPException(status_code=422, detail=f"You are in {MAX_LEAGUES} leagues already")
    name = " ".join(body.name.split())
    for _ in range(5):
        code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(8))
        if not db.execute(text("SELECT 1 FROM leagues WHERE invite_code = :c"), {"c": code}).first():
            break
    league_id = db.execute(text("""INSERT INTO leagues (name, owner_id, invite_code, season_year)
                                   VALUES (:n, CAST(:u AS uuid), :c, :y) RETURNING id"""),
                           {"n": name, "u": player.user_id, "c": code, "y": body.season}).scalar()
    db.execute(text("INSERT INTO league_members (league_id, user_id) VALUES (:l, CAST(:u AS uuid))"),
               {"l": league_id, "u": player.user_id})
    db.commit()
    return {"id": league_id, "name": name, "invite_code": code}


@router.get("/invite/{code}")
def invite(code: str = Path(..., min_length=4, max_length=12), db: Session = Depends(game_db)):
    """What an invite link shows before joining: the league's name and how full it is."""
    row = db.execute(text("""
        SELECT l.id, l.name, l.season_year, p.display_name AS owner,
               (SELECT COUNT(*) FROM league_members m WHERE m.league_id = l.id) AS members
        FROM leagues l JOIN players p ON p.user_id = l.owner_id WHERE l.invite_code = :c
    """), {"c": code.upper()}).mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="This invite link does not exist (any more)")
    return {**dict(row), "max_members": MAX_MEMBERS}


@router.post("/leagues/join")
def join_league(body: JoinIn, player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    league = db.execute(text("SELECT id, name FROM leagues WHERE invite_code = :c FOR UPDATE"),
                        {"c": body.code.strip().upper()}).mappings().first()
    if league is None:
        raise HTTPException(status_code=404, detail="This invite link does not exist (any more)")
    if db.execute(text("SELECT 1 FROM league_members WHERE league_id = :l AND user_id = CAST(:u AS uuid)"),
                  {"l": league["id"], "u": player.user_id}).first():
        return {"id": league["id"], "name": league["name"], "joined": False}
    members = db.execute(text("SELECT COUNT(*) FROM league_members WHERE league_id = :l"), {"l": league["id"]}).scalar()
    if members >= MAX_MEMBERS:
        raise HTTPException(status_code=409, detail=f"This league is full ({MAX_MEMBERS} players)")
    if _league_count(db, player.user_id) >= MAX_LEAGUES:
        raise HTTPException(status_code=422, detail=f"You are in {MAX_LEAGUES} leagues already")
    db.execute(text("INSERT INTO league_members (league_id, user_id) VALUES (:l, CAST(:u AS uuid))"),
               {"l": league["id"], "u": player.user_id})
    db.commit()
    return {"id": league["id"], "name": league["name"], "joined": True}


@router.delete("/leagues/{league_id}/membership")
def leave_league(league_id: int = Path(..., ge=1), player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    """Leave a league. An owner who leaves hands it to the longest-standing member; the last one
    out deletes it."""
    league = db.execute(text("SELECT owner_id::text AS owner FROM leagues WHERE id = :l"), {"l": league_id}).first()
    if league is None:
        raise HTTPException(status_code=404, detail="League not found")
    db.execute(text("DELETE FROM league_members WHERE league_id = :l AND user_id = CAST(:u AS uuid)"),
               {"l": league_id, "u": player.user_id})
    heir = db.execute(text("SELECT user_id::text FROM league_members WHERE league_id = :l ORDER BY joined_at LIMIT 1"),
                      {"l": league_id}).scalar()
    if heir is None:
        db.execute(text("DELETE FROM leagues WHERE id = :l"), {"l": league_id})
    elif league.owner == player.user_id:
        db.execute(text("UPDATE leagues SET owner_id = CAST(:h AS uuid) WHERE id = :l"), {"h": heir, "l": league_id})
    db.commit()
    return {"left": True}


@router.get("/leagues/{league_id}")
def league(league_id: int = Path(..., ge=1), race_id: int | None = Query(None, ge=1),
           player: Player = Depends(signed_in), db: Session = Depends(game_db)):
    """A league's season table (with the AI) and one race side by side (the latest scored one,
    unless race_id is given). Members' picks show once that race is locked."""
    info = db.execute(text("SELECT id, name, invite_code, season_year, owner_id::text AS owner FROM leagues WHERE id = :l"),
                      {"l": league_id}).mappings().first()
    if info is None:
        raise HTTPException(status_code=404, detail="League not found")
    members = db.execute(text("""
        SELECT p.user_id::text AS user_id, p.display_name FROM league_members m JOIN players p ON p.user_id = m.user_id
        WHERE m.league_id = :l ORDER BY m.joined_at
    """), {"l": league_id}).mappings().all()
    if all(m["user_id"] != player.user_id for m in members):
        raise HTTPException(status_code=403, detail="Only members can see this league")
    season = info["season_year"]

    table = []
    ai_points, ai_races = 0, set()
    memo: dict = {}
    for m in members:
        scored, _ = season_records(db, m["user_id"], season, memo)
        table.append({"user_id": m["user_id"], "name": m["display_name"], "you": m["user_id"] == player.user_id,
                      "points": sum(r.score.total for r in scored), "races": len(scored),
                      "winners_called": sum(1 for r in scored if r.score.winner_right),
                      "podium_points": sum(r.score.podium for r in scored), "badges": badges(scored)})
        for r in scored:
            if r.ai_podium_points is not None and r.race_id not in ai_races:
                ai_races.add(r.race_id)
                ai_points += r.ai_podium_points
    table.sort(key=lambda t: (-t["points"], t["name"]))

    races = db.execute(text("""
        SELECT r.id, r.round_number, t.name AS track, r.race_date, r.safety_car_periods, r.season_year
        FROM races r JOIN tracks t ON t.id = r.track_id WHERE r.season_year = :y ORDER BY r.round_number
    """), {"y": season}).mappings().all()
    chosen = None
    if race_id is not None:
        chosen = next((dict(r) for r in races if r["id"] == race_id), None)
    if chosen is None:          # the latest locked race, else the next one
        now = _now()
        locked = [dict(r) for r in races if now >= lock_time(db, r["id"], r["race_date"])]
        chosen = locked[-1] if locked else (dict(races[0]) if races else None)
    race_view = None
    if chosen is not None:
        race_view = _league_race(db, chosen, members, player)
    return {"id": info["id"], "name": info["name"], "invite_code": info["invite_code"], "season": season,
            "owner": info["owner"] == player.user_id, "max_members": MAX_MEMBERS,
            "table": table, "ai": {"podium_points": ai_points, "races": len(ai_races)},
            "races": [{"race_id": r["id"], "round": r["round_number"], "track": r["track"]} for r in races],
            "race": race_view}


def _league_race(db: Session, race: dict, members, player: Player) -> dict:
    locked = _now() >= lock_time(db, race["id"], race["race_date"])
    result = outcome(db, race)
    win, chance = model_chances(db, race["id"])
    rows = []
    for m in members:
        pick = _my_pick(db, m["user_id"], race["id"])
        mine = m["user_id"] == player.user_id
        visible = pick is not None and (locked or mine)
        score = score_pick(pick, result, chance) if pick and result else None
        rows.append({"user_id": m["user_id"], "name": m["display_name"], "you": mine, "picked": pick is not None,
                     "pick": _pick_json(pick) if visible else None, "score": score.as_dict() if score else None})
    ai = ai_pick(win) if locked else None
    rows.sort(key=lambda r: (-(r["score"]["total"] if r["score"] else -1), r["name"]))
    ids = {d for r in rows if r["pick"] for d in (r["pick"]["p1"], r["pick"]["p2"], r["pick"]["p3"], r["pick"]["pole"]) if d}
    if result:
        ids |= set(result.podium) | ({result.pole} if result.pole else set())
    if ai:
        ids |= set(ai.podium)
    return {"race_id": race["id"], "round": race["round_number"], "track": race["track"], "locked": locked,
            "result": None if result is None else {"podium": list(result.podium), "pole": result.pole,
                                                   "safety_car": result.safety_car},
            "players": rows,
            "ai": None if ai is None else {"pick": _pick_json(ai), "score": score_pick(ai, result).as_dict() if result else None},
            "names": {str(k): v for k, v in _names(db, ids).items()}}
