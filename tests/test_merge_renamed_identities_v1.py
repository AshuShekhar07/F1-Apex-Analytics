"""merge_renamed_identities_v1 and the loader rule in driver_names: a team or driver created a
second time under Jolpica's name is recognised by its car numbers within the season."""

from sqlalchemy import create_engine, text

from driver_names import known_driver_id, known_team_id, same_person
from merge_renamed_identities_v1 import merge_driver_copy, merge_team, renamed, reset_projections


def entry(season, rnd, car, team_id, team, driver_id, driver):
    return {"season": season, "round": rnd, "car": car, "team_id": team_id, "team": team,
            "driver_id": driver_id, "driver": driver}


SEASON = [
    # rounds 1-2 from F1 timing, round 3 from Jolpica
    entry(2026, 1, 3, 2, "Red Bull Racing", 16, "Max Verstappen"), entry(2026, 1, 6, 2, "Red Bull Racing", 53, "Isack Hadjar"),
    entry(2026, 1, 12, 10, "Mercedes", 65, "Kimi Antonelli"), entry(2026, 1, 63, 10, "Mercedes", 29, "George Russell"),
    entry(2026, 2, 3, 2, "Red Bull Racing", 16, "Max Verstappen"), entry(2026, 2, 6, 2, "Red Bull Racing", 53, "Isack Hadjar"),
    entry(2026, 2, 12, 10, "Mercedes", 65, "Kimi Antonelli"), entry(2026, 2, 63, 10, "Mercedes", 29, "George Russell"),
    entry(2026, 3, 3, 25, "Red Bull", 16, "Max Verstappen"), entry(2026, 3, 6, 25, "Red Bull", 53, "Isack Hadjar"),
    entry(2026, 3, 12, 10, "Mercedes", 78, "Andrea Kimi Antonelli"), entry(2026, 3, 63, 10, "Mercedes", 29, "George Russell"),
    entry(2026, 3, 34, 25, "Red Bull", 90, "Rookie Driver"),          # first practice outing: a new car number
]


def test_renamed_team_and_driver_are_found_by_car_number():
    teams = renamed(SEASON, "team_id", "team", single_car=False)
    drivers = renamed(SEASON, "driver_id", "driver", single_car=True)
    assert [(t["copy"], t["original"], t["from_round"]) for t in teams] == [(25, 2, 3)]
    assert [(d["copy"], d["original"], d["from_round"]) for d in drivers] == [(78, 65, 3)]


def test_a_different_surname_or_an_overlap_is_not_a_copy():
    replaced = SEASON[:-1] + [entry(2026, 3, 12, 10, "Mercedes", 91, "Someone Else")]
    assert renamed([e for e in replaced if e["driver_id"] != 78], "driver_id", "driver", single_car=True) == []
    overlap = SEASON + [entry(2026, 4, 3, 2, "Red Bull Racing", 16, "Max Verstappen")]   # the original races on
    assert renamed(overlap, "team_id", "team", single_car=False) == []


def test_a_team_known_from_an_earlier_season_is_not_a_copy():
    older = SEASON + [entry(2025, 5, 99, 25, "Red Bull", 92, "Old Driver")]
    assert renamed(older, "team_id", "team", single_car=False) == []


def test_a_new_team_taking_over_the_cars_is_not_a_copy():
    # 2018: Racing Point Force India replaced Force India from round 14 and started from zero points
    season = [entry(2018, rnd, car, 7, "Force India", d, n) for rnd in (12, 13) for car, d, n in ((11, 1, "Sergio Perez"),
                                                                                               (31, 2, "Esteban Ocon"))]
    season += [entry(2018, 14, car, 11, "Racing Point", d, n) for car, d, n in ((11, 1, "Sergio Perez"), (31, 2, "Esteban Ocon"))]
    assert renamed(season, "team_id", "team", single_car=False) == []


def test_similar_team_names():
    from driver_names import similar_team_names
    assert similar_team_names("Red Bull", "Red Bull Racing") and similar_team_names("RB F1 Team", "Racing Bulls")
    assert similar_team_names("Alpine F1 Team", "Alpine") and similar_team_names("Cadillac F1 Team", "Cadillac")
    assert not similar_team_names("Racing Point", "Force India") and not similar_team_names("Racing Point", "Racing Bulls")


def test_same_person_compares_surnames():
    assert same_person("Kimi Antonelli", "Andrea Kimi Antonelli")
    assert same_person("Nico Hülkenberg", "Nico Hulkenberg")
    assert not same_person("Kimi Antonelli", "Kimi Raikkonen")


def _season(db):
    # fixed ids far from the fixture's (it inserts with explicit ids, so sequences are not advanced)
    db.execute(text("INSERT INTO tracks (id, name, country) VALUES (9201, 'Merge Ring', 'X')"))
    for rnd in (1, 2, 3):
        db.execute(text("""INSERT INTO races (id, track_id, season_year, round_number, race_date)
                           VALUES (:i, 9201, 2032, :r, :d)"""), {"i": 9200 + rnd, "r": rnd, "d": f"2032-0{rnd}-01"})
    for i, name in ((9201, "Red Bull Racing"), (9225, "Red Bull")):
        db.execute(text("INSERT INTO teams (id, name) VALUES (:i, :n)"), {"i": i, "n": name})
    for i, name in ((9265, "Kimi Antonelli"), (9278, "Andrea Kimi Antonelli")):
        db.execute(text("INSERT INTO drivers (id, name) VALUES (:i, :n)"), {"i": i, "n": name})
    for rnd, team, driver in ((1, 9201, 9265), (2, 9201, 9265), (3, 9225, 9278)):
        db.execute(text("""INSERT INTO race_entries (id, race_id, driver_id, team_id, car_number)
                           VALUES (:i, :r, :d, :t, 12)"""), {"i": 9200 + rnd, "r": 9200 + rnd, "d": driver, "t": team})
        db.execute(text("INSERT INTO sessions (id, race_id, session_type) VALUES (:i, :r, 'R')"),
                   {"i": 9200 + rnd, "r": 9200 + rnd})
        db.execute(text("""INSERT INTO race_results (session_id, race_entry_id, finishing_position, points, status)
                           VALUES (:s, :e, 1, 25, 'Finished')"""), {"s": 9200 + rnd, "e": 9200 + rnd})
    for rnd in (2, 3):
        db.execute(text("""INSERT INTO championship_projections (season_year, after_round, kind, entity_id, model_version,
                           p_title, points_now, expected_points, weekends_left)
                           VALUES (2032, :r, 'drivers', 9265, 'test', 0.5, 50, 75, 1)"""), {"r": rnd})


def test_merge_repoints_entries_and_results_and_resets_projections(fixture_db_url):
    engine = create_engine(fixture_db_url)
    with engine.connect() as db:
        trans = db.begin()
        try:
            _season(db)
            log = []
            merge_team(db, 9225, 9201, log)
            merge_driver_copy(db, 9278, 9265, log)
            assert reset_projections(db, [{"season": 2032, "from_round": 3}]) == {2032: 3}
            rows = db.execute(text("""SELECT re.race_id, re.team_id, re.driver_id, rr.points FROM race_entries re
                                      JOIN race_results rr ON rr.race_entry_id = re.id
                                      WHERE re.race_id BETWEEN 9201 AND 9203 ORDER BY 1""")).all()
            assert [(t, d) for _, t, d, _ in rows] == [(9201, 9265)] * 3
            assert sum(float(p) for *_, p in rows) == 75                # every point under one driver and team
            assert db.execute(text("SELECT COUNT(*) FROM teams WHERE id = 9225")).scalar() == 0
            assert db.execute(text("SELECT COUNT(*) FROM drivers WHERE id = 9278")).scalar() == 0
            assert db.execute(text("""SELECT after_round FROM championship_projections WHERE season_year = 2032"""
                                   )).scalars().all() == [2]
        finally:
            trans.rollback()


def test_loader_reuses_the_cars_team_and_driver_earlier_in_the_season(fixture_db_url):
    engine = create_engine(fixture_db_url)
    with engine.connect() as db:
        trans = db.begin()
        try:
            _season(db)
            db.execute(text("UPDATE race_entries SET team_id = 9201, driver_id = 9265 WHERE id = 9203"))
            db.execute(text("DELETE FROM drivers WHERE id = 9278"))
            assert known_team_id(db, "Red Bull Racing", 9203, 12) == 9201       # exact name
            assert known_team_id(db, "Red Bull Racing Honda", 9203, 12) == 9201  # the car's team in round 2
            assert known_team_id(db, "Some Other Team", 9203, 12) is None       # a different team: new
            assert known_team_id(db, "Red Bull", 9201, 12) == 9225              # round 1: only the name
            assert known_driver_id(db, "Andrea Kimi Antonelli", 9203, 12) == 9265
            assert known_driver_id(db, "Someone Else", 9203, 12) is None        # other surname: a new driver
            assert known_driver_id(db, "Andrea Kimi Antonelli", 9201, 12) is None
        finally:
            trans.rollback()
