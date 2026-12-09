"""openf1_fill_v1: OpenF1 timing turned into what FastF1 used to store, with FastF1's rules,
only where data is missing."""

from datetime import date, datetime, timezone

from sqlalchemy import create_engine, text

from openf1_fill_v1 import (
    deleted_laps,
    fill_race,
    is_final,
    lap_rows,
    lap_status,
    neutralisation_counts,
    pit_visits,
    quali_times,
    race_positions,
    rain_onset_lap,
    same_driver,
    status_samples,
    ts,
    tyres,
    weather_summary,
    weekend_sessions,
)

T0 = datetime(2026, 11, 1, 20, 0, tzinfo=timezone.utc).timestamp()


def iso(seconds_after_start: float) -> str:
    return datetime.fromtimestamp(T0 + seconds_after_start, timezone.utc).isoformat()


def lap(car, n, start, duration, **extra):
    return {"driver_number": car, "lap_number": n, "date_start": iso(start), "lap_duration": duration, **extra}


def msg(at, message, **extra):
    return {"date": iso(at), "message": message, "category": extra.pop("category", "Other"), **extra}


def test_iso_dates_become_unix_seconds():
    assert ts("2026-11-01T20:00:00+00:00") == T0
    assert ts(None) is None and ts("not a date") is None


def test_positions_follow_the_order_the_cars_completed_each_lap():
    laps = [lap(1, 1, 100, 90), lap(2, 1, 100, 91), lap(3, 1, 100, 95),
            lap(1, 2, 190, 85), lap(2, 2, 191, None), lap(2, 3, 278.5, 90),   # car 2's lap 2 ends when lap 3 starts
            lap(3, 2, 195, 82),                                               # car 3 passes car 2 on lap 2 (277 s)
            lap(4, 1, 100, None)]                                             # crashed on lap 1: no position
    positions = race_positions(laps)
    assert [positions[(c, 1)] for c in (1, 2, 3)] == [1, 2, 3]
    assert positions[(1, 2)] == 1 and positions[(3, 2)] == 2 and positions[(2, 2)] == 3
    assert (4, 1) not in positions


def test_tyre_life_is_age_when_fitted_plus_laps_on_it():
    stints = [{"driver_number": 1, "lap_start": 1, "lap_end": 2, "compound": "MEDIUM", "tyre_age_at_start": 0},
              {"driver_number": 1, "lap_start": 3, "lap_end": None, "compound": "SOFT", "tyre_age_at_start": 3}]
    t = tyres(stints, {1: 4})
    assert t[(1, 1)] == ("MEDIUM", 1, True) and t[(1, 2)] == ("MEDIUM", 2, True)
    assert t[(1, 3)] == ("SOFT", 4, False) and t[(1, 4)] == ("SOFT", 5, False)   # open stint runs to the last lap


def test_stints_are_lined_up_with_the_pit_stops():
    visits = [{"car": 1, "lap": 3, "stop": 2.4}, {"car": 1, "lap": 6, "stop": 2.2}, {"car": 1, "lap": 8, "stop": 0.0}]
    stints = [{"driver_number": 1, "lap_start": 1, "lap_end": 3, "compound": "MEDIUM", "tyre_age_at_start": 0},
              {"driver_number": 1, "lap_start": 3, "lap_end": 10, "compound": "HARD", "tyre_age_at_start": 0}]
    t = tyres(stints, {1: 10}, visits)
    # OpenF1 started the HARD stint on the in-lap (3): it starts on the out-lap, as in FastF1
    assert t[(1, 3)] == ("MEDIUM", 3, True) and t[(1, 4)] == ("HARD", 1, True) and t[(1, 6)] == ("HARD", 3, True)
    # a stop on lap 6 OpenF1 has no new stint for: tyre life unknown from lap 7, not 4, 5, 6...
    assert t[(1, 7)] == ("HARD", None, None) and t[(1, 10)] == ("HARD", None, None)
    # a drive-through (lap 8, no stop) changes no tyres: on its own it would not make them unknown
    assert tyres(stints, {1: 10}, visits[:1] + visits[2:])[(1, 10)] == ("HARD", 7, True)


def test_pit_visits_end_at_the_given_date_and_skip_cars_leaving_for_the_grid():
    visits = pit_visits([{"driver_number": 3, "lap_number": 27, "date": iso(1000), "lane_duration": 22.5},
                         {"driver_number": 10, "lap_number": 1, "date": iso(-3000), "lane_duration": None}])
    assert visits == [{"car": 3, "lap": 27, "pit_in": T0 + 977.5, "pit_out": T0 + 1000, "lane": 22.5, "stop": None}]


def test_deleted_laps_from_race_control_and_reinstated_ones_undone():
    messages = [msg(10, "CAR 18 (STR) TIME 1:29.337 DELETED - TRACK LIMITS AT TURN 4 LAP 3 15:02:38"),
                msg(20, "CAR 11 (PER) LAP DELETED - TRACK LIMITS AT TURN 1 LAP 7 15:15:49 (PIT)"),
                msg(30, "CAR 44 (HAM) TIME 1:23.081 DELETED - TRACK LIMITS AT TURN 13 LAP 10 15:36:40"),
                msg(40, "CAR 44 (HAM) TIME 1:23.081 REINSTATED LAP 10 15:40:00")]
    assert deleted_laps(messages) == {(18, 3): "TRACK LIMITS AT TURN 4", (11, 7): "TRACK LIMITS AT TURN 1"}


def test_status_vsc_ends_at_track_clear_and_sc_at_the_leaders_next_lap():
    messages = [msg(100, "VSC DEPLOYED", category="SafetyCar"),
                msg(160, "VSC ENDING", category="SafetyCar"),
                msg(170, "TRACK CLEAR", category="Flag", flag="CLEAR", scope="Track"),
                msg(300, "SAFETY CAR DEPLOYED", category="SafetyCar"),
                msg(500, "SAFETY CAR IN THIS LAP", category="SafetyCar"),
                msg(900, "CHEQUERED FLAG", category="Flag", flag="CHEQUERED", scope="Track")]
    samples = status_samples(messages, T0, {1: T0 + 10, 5: T0 + 450, 6: T0 + 560, 7: T0 + 650})
    assert [(t - T0, c) for t, c in samples] == [(0, "1"), (100, "6"), (160, "7"), (170, "1"), (300, "4"), (560, "1")]
    assert neutralisation_counts(samples) == (1, 1, 0)      # the chequered flag is not a red flag


def test_status_red_flag_and_restart_behind_the_safety_car():
    messages = [msg(100, "SAFETY CAR DEPLOYED", category="SafetyCar"),
                msg(150, "RED FLAG - RACE SUSPENDED"),
                msg(400, "SESSION STARTED", category="SessionStatus"),
                msg(500, "SAFETY CAR IN THIS LAP", category="SafetyCar")]
    samples = status_samples(messages, T0, {9: T0 + 600})
    assert [c for _, c in samples] == ["1", "4", "5", "4", "1"]
    assert neutralisation_counts(samples) == (2, 0, 1)      # as FastF1's sample count: SC before and after


def test_status_rules_checked_against_fastf1_on_spa_monaco_zandvoort_and_kuala_lumpur():
    lead = {n: T0 + 100 * n for n in range(1, 30)}            # racing laps of 100 s ...
    lead.update({n: T0 + 1000 + 150 * (n - 10) for n in range(10, 15)})   # ... laps 10-13 behind the SC (150 s)
    for n in range(15, 30):
        lead[n] = T0 + 1750 + 100 * (n - 15)
    # 2026 Monaco / Zandvoort / Monza: a stewards' note is not a red flag, and the Safety Car's
    # lights before a standing restart do not make it a Safety Car restart
    monaco = [msg(500, "RED FLAG - RACE SUSPENDED"), msg(900, "SAFETY CAR LIGHTS ON"),
              msg(1000, "SESSION STARTED", category="SessionStatus"), msg(1047, "STANDING START"),
              msg(1200, "INCIDENT INVOLVING CAR 6 (HAD) NOTED - RED FLAG INFRINGEMENT")]
    assert neutralisation_counts(status_samples(monaco, T0, lead)) == (0, 0, 1)
    # 2026 Kuala Lumpur: a stopped start is a red flag; the start after it is not behind the SC
    kl = [msg(-60, "FORMATION LAP(S) BEHIND SAFETY CAR"), msg(0, "STARTING PROCEDURE SUSPENDED"),
          msg(900, "SAFETY CAR LIGHTS ON"), msg(1000, "SESSION STARTED", category="SessionStatus")]
    assert neutralisation_counts(status_samples(kl, T0, lead)) == (0, 0, 1)
    # 2025 Spa: stopped start and red flag (one stoppage), then 'RACE WILL START BEHIND THE SAFETY CAR'
    spa = [msg(0, "STARTING PROCEDURE SUSPENDED"), msg(14, "RED FLAG", category="Flag", flag="RED"),
           msg(950, "RACE WILL START BEHIND THE SAFETY CAR"), msg(1000, "SESSION STARTED", category="SessionStatus")]
    samples = status_samples(spa, T0, lead)
    assert neutralisation_counts(samples) == (1, 0, 1)
    # race control never called the Safety Car in: it ends when the leader is at racing pace (lap 15)
    assert [(t - T0, c) for t, c in samples if c == "1"][-1] == (1750, "1")


def test_status_yellow_while_any_sector_is_yellow():
    messages = [msg(10, "YELLOW IN TRACK SECTOR 3", category="Flag", flag="YELLOW", scope="Sector", sector=3),
                msg(12, "DOUBLE YELLOW IN TRACK SECTOR 4", category="Flag", flag="DOUBLE YELLOW", scope="Sector", sector=4),
                msg(20, "CLEAR IN TRACK SECTOR 3", category="Flag", flag="CLEAR", scope="Sector", sector=3),
                msg(25, "CLEAR IN TRACK SECTOR 4", category="Flag", flag="CLEAR", scope="Sector", sector=4)]
    assert [(t - T0, c) for t, c in status_samples(messages, T0, {})] == [(0, "1"), (10, "2"), (25, "1")]


def test_lap_status_uses_fastf1s_overlap_rule():
    samples = [(0.0, "1"), (100.0, "2"), (120.0, "1"), (300.0, "4")]
    assert lap_status(10, 90, samples) == "1"
    assert lap_status(90, 190, samples) == "12"           # contains the yellow
    assert lap_status(250, 350, samples) == "14"           # ends under the Safety Car
    assert lap_status(None, None, samples) is None


def test_weather_summary_and_rain_onset_on_race_time():
    weather = [{"date": iso(-600), "air_temperature": 20, "track_temperature": 30, "humidity": 50, "wind_speed": 1,
                "rainfall": 0},
               {"date": iso(250), "air_temperature": 21, "track_temperature": 31, "humidity": 60, "wind_speed": 2,
                "rainfall": 1}]
    assert weather_summary(weather) == {"air": 20.5, "track": 30.5, "humidity": 55.0, "wind": 1.5, "rain": True}
    laps = [lap(1, 1, 0, 100), lap(2, 1, 0, 110), lap(1, 2, 100, 100), lap(2, 2, 110, 110), lap(1, 3, 200, 100)]
    assert rain_onset_lap(weather, laps) == 3              # lap 2 ends 205 on average, lap 3 at 300
    assert rain_onset_lap(weather[:1], laps) is None
    assert weather_summary([]) is None


def test_qualifying_times_from_session_result():
    times = quali_times([{"driver_number": 1, "position": 1, "duration": [80.1, 79.5, 79.0]},
                         {"driver_number": 2, "position": 20, "duration": [81.0, None, None]},
                         {"driver_number": 3, "position": 22, "duration": None},
                         {"driver_number": 4, "position": "RT", "duration": [82.0, None, None]}])   # 2026 Singapore
    assert times == {1: (80.1, 79.5, 79.0, 1), 2: (81.0, None, None, 20), 3: (None, None, None, 22),
                     4: (82.0, None, None, None)}


def test_same_driver_ignores_accents_case_and_given_names():
    assert same_driver("Nico Hülkenberg", {"last_name": "Hulkenberg", "full_name": "Nico HULKENBERG"})
    assert same_driver("Kimi Antonelli", {"full_name": "Andrea Kimi ANTONELLI"})
    assert not same_driver("Lando Norris", {"last_name": "Piastri"})


def test_sessions_are_final_after_the_flag_and_a_margin():
    race = {"date_end": iso(7200)}
    chequered = [msg(7000, "CHEQUERED FLAG")]
    assert not is_final(race, "R", chequered, T0 + 7200 + 1800)
    assert is_final(race, "R", chequered, T0 + 7200 + 3600)
    assert not is_final(race, "R", [], T0 + 7200 + 3600 * 5)     # no chequered flag: not over
    assert is_final({"date_end": iso(3600)}, "FP1", None, T0 + 3600 + 1800)


def test_weekend_sessions_match_the_grand_prix_by_date():
    sessions = [{"session_key": 1, "meeting_key": 7, "session_name": "Practice 1", "date_start": "2026-11-20T00:30:00+00:00"},
                {"session_key": 2, "meeting_key": 7, "session_name": "Race", "date_start": "2026-11-22T04:00:00+00:00"},
                {"session_key": 3, "meeting_key": 8, "session_name": "Race", "date_start": "2026-11-29T16:00:00+00:00"}]
    # Las Vegas: the race is on the 21st locally and the 22nd in UTC
    assert {c: s["session_key"] for c, s in weekend_sessions(sessions, date(2026, 11, 21)).items()} == {"FP1": 1, "R": 2}
    assert weekend_sessions(sessions, date(2026, 6, 1)) == {}


def test_lap_rows_put_pit_times_on_the_in_and_out_laps():
    laps = [lap(5, 1, 180, 90, duration_sector_1=30, duration_sector_2=30, duration_sector_3=30, st_speed=320),
            lap(5, 2, 270, 110), lap(5, 3, 380, 90, is_pit_out_lap=True)]
    stints = [{"driver_number": 5, "lap_start": 1, "lap_end": 2, "compound": "MEDIUM", "tyre_age_at_start": 0},
              {"driver_number": 5, "lap_start": 3, "lap_end": 3, "compound": "HARD", "tyre_age_at_start": 0}]
    pits = [{"driver_number": 5, "lap_number": 2, "date": iso(395), "lane_duration": 22.0}]
    rows = {r["n"]: r for r in lap_rows("R", laps, stints, pits, [], T0, {5: 50}, 9)}
    assert rows[1]["start"] == 180 and rows[1]["st"] == 320 and rows[1]["c"] == "MEDIUM" and rows[1]["pos"] == 1
    assert rows[2]["pit_in"] == 373 and rows[2]["pit_out"] is None
    assert rows[3]["pit_out"] == 395 and rows[3]["c"] == "HARD" and rows[3]["life"] == 1
    assert rows[1]["status"] == "1" and not rows[1]["deleted"]
    assert all(r["pos"] is None for r in lap_rows("Q", laps, stints, pits, [], T0, {5: 50}, 9))


# --- the database part, on the fixture database --------------------------------------

RACE_DAY = date(2031, 3, 9)            # far from the fixture's races
R0 = datetime(2031, 3, 9, 15, 0, tzinfo=timezone.utc).timestamp()


def at(seconds):
    return datetime.fromtimestamp(R0 + seconds, timezone.utc).isoformat()


def fake_openf1(calls):
    sessions = {
        501: {"session_key": 501, "meeting_key": 99, "session_name": "Qualifying", "date_start": at(-86400),
              "date_end": at(-86400 + 3600)},
        502: {"session_key": 502, "meeting_key": 99, "session_name": "Race", "date_start": at(0), "date_end": at(7200)},
    }
    data = {
        (502, "laps"): [{"driver_number": n, "lap_number": k, "date_start": at(200 + 90 * (k - 1) + n), "lap_duration": 90}
                        for n in (71, 72) for k in (1, 2, 3)],
        (502, "stints"): [{"driver_number": n, "lap_start": 1, "lap_end": 3, "compound": "SOFT", "tyre_age_at_start": 0}
                          for n in (71, 72)],
        (502, "pit"): [], (502, "weather"): [{"date": at(10), "air_temperature": 20, "track_temperature": 30,
                                               "humidity": 40, "wind_speed": 1, "rainfall": 0}],
        (502, "race_control"): [{"date": at(400), "category": "SafetyCar", "message": "SAFETY CAR DEPLOYED"},
                                {"date": at(420), "category": "SafetyCar", "message": "SAFETY CAR IN THIS LAP"},
                                {"date": at(500), "category": "Flag", "flag": "CHEQUERED", "scope": "Track",
                                 "message": "CHEQUERED FLAG"}],
        (501, "laps"): [{"driver_number": n, "lap_number": 1, "date_start": at(-86000), "lap_duration": 80 + n / 100}
                        for n in (71, 72)],
        (501, "stints"): [], (501, "pit"): [], (501, "race_control"): [],
        (501, "weather"): [{"date": at(-86300), "air_temperature": 18, "track_temperature": 25,
                            "humidity": 45, "wind_speed": 2, "rainfall": 0}],
        (501, "session_result"): [{"driver_number": 71, "position": 1, "duration": [80.71, None, None]},
                                  {"driver_number": 72, "position": 2, "duration": [80.72, None, None]}],
    }

    def fetch(path, session_key):
        calls.append((path, session_key))
        return data.get((session_key, path), [])
    return list(sessions.values()), fetch


def _weekend(db):
    # fixed ids: the fixture inserts its rows with explicit ids, so the sequences are not advanced
    track, race, team = 9101, 9101, 9101
    db.execute(text("INSERT INTO tracks (id, name, country) VALUES (:i, 'Test Ring', 'Nowhere')"), {"i": track})
    db.execute(text("""INSERT INTO races (id, track_id, season_year, round_number, race_date)
                       VALUES (:i, :t, 2031, 1, :d)"""), {"i": race, "t": track, "d": RACE_DAY})
    db.execute(text("INSERT INTO teams (id, name) VALUES (:i, 'Test Team')"), {"i": team})
    entries = {}
    for n in (71, 72):
        db.execute(text("INSERT INTO drivers (id, name) VALUES (:i, :n)"), {"i": 9100 + n, "n": f"Driver {n}"})
        db.execute(text("""INSERT INTO race_entries (id, race_id, driver_id, team_id, car_number)
                           VALUES (:i, :r, :d, :t, :c)"""), {"i": 9100 + n, "r": race, "d": 9100 + n, "t": team, "c": n})
        entries[n] = 9100 + n
    q, r = 9101, 9102
    db.execute(text("INSERT INTO sessions (id, race_id, session_type) VALUES (:i, :r, 'Q')"), {"i": q, "r": race})
    db.execute(text("INSERT INTO sessions (id, race_id, session_type) VALUES (:i, :r, 'R')"), {"i": r, "r": race})
    for n in (71, 72):
        db.execute(text("INSERT INTO qualifying_results (session_id, race_entry_id, final_position) VALUES (:s, :e, :p)"),
                   {"s": q, "e": entries[n], "p": n - 70})
        db.execute(text("""INSERT INTO race_results (session_id, race_entry_id, finishing_position, status)
                           VALUES (:s, :e, :p, 'Finished')"""), {"s": r, "e": entries[n], "p": n - 70})
    return {"id": race, "round_number": 1, "race_date": RACE_DAY, "safety_car_periods": None, "track": "Test Ring"}, q, r, entries


def test_fill_race_fills_once_and_leaves_fastf1_data_alone(fixture_db_url):
    engine = create_engine(fixture_db_url)
    with engine.connect() as db:
        trans = db.begin()
        try:
            race, q, r, entries = _weekend(db)
            # qualifying laps already loaded by FastF1 for car 71: kept as they are
            db.execute(text("INSERT INTO laps (session_id, race_entry_id, lap_number, lap_time) VALUES (:s, :e, 1, 79.0)"),
                       {"s": q, "e": entries[71]})
            calls = []
            sessions, fetch = fake_openf1(calls)
            done = fill_race(db, race, 2031, fetch, sessions, R0 + 7200 + 3600 + 1, apply=True)
            assert "R: 6 laps for 2 cars" in done and "Q: times for 2 drivers" in done
            assert not any(d.startswith("Q:") and "laps" in d for d in done)         # Q had laps: not touched

            laps = db.execute(text("""SELECT re.car_number, l.lap_number, l.lap_time, l.position, l.tire_compound,
                                             l.tyre_life_laps, l.track_status_code, l.lap_start_time_seconds
                                      FROM laps l JOIN race_entries re ON re.id = l.race_entry_id
                                      WHERE l.session_id = :s ORDER BY 1, 2"""), {"s": r}).all()
            assert [(c, n, p) for c, n, _, p, *_ in laps] == [(71, 1, 1), (71, 2, 1), (71, 3, 1),
                                                              (72, 1, 2), (72, 2, 2), (72, 3, 2)]
            assert laps[0].tire_compound == "SOFT" and float(laps[2].tyre_life_laps) == 3
            # SC from 400 s until the leader starts lap 3 (451 s): lap 2 runs into it, lap 3 out of it
            assert [x.track_status_code for x in laps[:3]] == ["1", "14", "41"]
            assert float(laps[0].lap_start_time_seconds) == 271.0
            assert db.execute(text("SELECT lap_time FROM laps WHERE session_id = :s"), {"s": q}).scalars().all() == [79.0]
            assert [float(t) for t in db.execute(text(
                "SELECT q1_time FROM qualifying_results WHERE session_id = :s ORDER BY final_position"),
                {"s": q}).scalars()] == [80.71, 80.72]
            assert db.execute(text("SELECT safety_car_periods, vsc_periods, red_flags FROM races WHERE id = :r"),
                              {"r": race["id"]}).one() == (1, 0, 0)
            assert db.execute(text("SELECT DISTINCT source FROM session_track_status_intervals WHERE session_id = :s"),
                              {"s": r}).scalars().all() == ["openf1"]
            assert db.execute(text("SELECT rainfall FROM session_weather WHERE session_id = :s"), {"s": r}).scalar() is False

            # a second run finds nothing missing and asks OpenF1 nothing
            calls.clear()
            race["safety_car_periods"] = 1
            assert fill_race(db, race, 2031, fetch, sessions, R0 + 7200 + 3600 + 1, apply=True) == []
            assert calls == []
        finally:
            trans.rollback()


def test_fill_race_waits_until_the_race_is_over(fixture_db_url):
    engine = create_engine(fixture_db_url)
    with engine.connect() as db:
        trans = db.begin()
        try:
            race, _, r, _ = _weekend(db)
            sessions, fetch = fake_openf1([])
            done = fill_race(db, race, 2031, fetch, sessions, R0 + 7200 + 600, apply=True)   # 10 min after the end
            assert not any(d.startswith("R:") for d in done)
            assert db.execute(text("SELECT COUNT(*) FROM laps WHERE session_id = :s"), {"s": r}).scalar() == 0
        finally:
            trans.rollback()
