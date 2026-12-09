"""prediction_game_v1: scoring a podium pick, the AI's pick, badges, Wrapped and the crowd."""

from prediction_game_v1 import (
    Outcome,
    Pick,
    RaceRecord,
    Score,
    ai_pick,
    badges,
    crowd,
    score_pick,
    wrapped,
)

RESULT = Outcome(podium=(1, 2, 3), pole=2, safety_car=True)


def test_exact_places_and_podium_drivers():
    s = score_pick(Pick(1, 3, 9), RESULT)
    assert (s.exact, s.on_podium, s.podium, s.total) == (1, 1, 15, 15)     # 1 right place, 3 on the podium
    assert s.winner_right and not s.perfect


def test_perfect_podium_pole_and_safety_car():
    s = score_pick(Pick(1, 2, 3, pole=2, safety_car=True), RESULT)
    assert s.perfect and s.podium == 30 and s.total == 30 + 10 + 5 + 3
    wrong = score_pick(Pick(1, 2, 3, pole=1, safety_car=False), RESULT)
    assert wrong.total == 40 and wrong.pole is False and wrong.safety_car is False


def test_unknown_parts_score_nothing_and_say_unknown():
    s = score_pick(Pick(1, 2, 3, pole=2, safety_car=True), Outcome(podium=(1, 2, 3)))
    assert s.pole is None and s.safety_car is None and s.total == 40


def test_bold_calls_and_joker():
    s = score_pick(Pick(3, 9, 8, joker=True), RESULT, podium_chance={3: 0.12, 9: 0.05})
    # 3 was on the podium (5) with a 12% model chance: a bold call (+3); 9 was not on the podium
    assert s.bold == [3] and s.total == (5 + 3) * 2 and s.joker


def test_a_short_podium_scores_what_is_known():
    s = score_pick(Pick(1, 2, 3), Outcome(podium=(1,)))
    assert s.exact == 1 and s.total == 10 and not s.perfect


def test_ai_picks_its_three_most_likely_winners():
    assert ai_pick({5: 0.1, 1: 0.5, 3: 0.3, 2: 0.1}) == Pick(1, 3, 2)
    assert ai_pick({1: 0.9, 2: 0.1}) is None


def record(rnd, pick, outcome, ai=None, chance=None):
    return RaceRecord(rnd, rnd, f"Track {rnd}", pick, score_pick(pick, outcome, chance), ai)


def test_badges():
    win = Outcome(podium=(1, 2, 3))
    recs = [record(1, Pick(1, 9, 8), win, ai=0), record(2, Pick(1, 2, 3, joker=True), win, ai=30),
            record(3, Pick(1, 3, 2), win, ai=30)]
    assert badges(recs) == ["first_pick", "winner", "perfect", "streak3", "joker"]
    assert "beat_ai" not in badges(recs)                    # 10 + 30 + 20 = 60 against 60
    assert "beat_ai" in badges(recs + [record(4, Pick(1, 2, 3), win, ai=0)])
    assert badges([]) == []


def test_wrapped_season_numbers():
    win = Outcome(podium=(1, 2, 3))
    recs = [record(1, Pick(1, 2, 3), win, ai=10), record(2, Pick(4, 5, 1), win, ai=40)]
    w = wrapped(recs, {1: "Driver One"})
    assert w["races"] == 2 and w["points"] == 40 + 5 and w["winners_called"] == 1
    assert w["best_race"]["race_id"] == 1 and w["worst_race"]["race_id"] == 2
    assert w["favourite_driver"] == {"driver_id": 1, "name": "Driver One", "picked": 2}
    assert w["vs_ai"] == {"races": 2, "won": 1, "drawn": 0, "you": 35, "ai": 50}
    assert wrapped([], {}) == {"races": 0}


def test_crowd_shares():
    c = crowd([Pick(1, 2, 3), Pick(1, 3, 4), Pick(2, 1, 3)])
    assert c["players"] == 3
    first = c["drivers"][0]
    assert first["driver_id"] in (1, 3) and first["podium_share"] == 1.0
    assert next(d for d in c["drivers"] if d["driver_id"] == 1)["win_share"] == round(2 / 3, 3)


def test_score_as_dict_has_every_part():
    assert set(Score().as_dict()) == {"total", "podium_points", "exact", "on_podium", "perfect", "bold_calls",
                                      "pole_right", "safety_car_right", "joker", "winner_right"}
