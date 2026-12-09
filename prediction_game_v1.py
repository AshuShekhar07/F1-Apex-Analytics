"""Prediction game: how a pick is scored, and what a season adds up to (badges, Wrapped).

Pure functions: app/routers/game.py reads picks and results from the database and calls these.
Scores are worked out when asked for, from the stored results, so a result changed after the
race (a penalty) changes the score too. Nothing here is read by the prediction models.

A pick: P1, P2, P3 of the Grand Prix, optionally pole and "will there be a Safety Car", and a
joker (doubles that race; one per season). Picks lock when qualifying starts.

  podium     10 for the right driver in the right place, 5 for a driver on the podium in another
  perfect    +10 when all three are in the right place
  bold call  +3 for each podium driver picked whom the model, before qualifying, gave under a
             20% podium chance (the model's frozen pre-qualifying prediction)
  pole       5 for the right pole sitter (qualifying P1)
  safety car 3 when right about a full Safety Car (a VSC is not one)
  joker      the race's total counts twice

The AI plays too: its picks are the model's three most likely winners before qualifying, in
order (the model gives win and podium chances, not a finishing order), scored on the podium
rules alone; "beat the AI" compares podium points.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

EXACT, ON_PODIUM, PERFECT, BOLD, POLE, SAFETY_CAR = 10, 5, 10, 3, 5, 3
BOLD_BELOW = 0.20          # model podium chance under which a correct podium pick is a bold call
JOKERS_PER_SEASON = 1


@dataclass(frozen=True)
class Pick:
    p1: int
    p2: int
    p3: int
    pole: int | None = None
    safety_car: bool | None = None
    joker: bool = False

    @property
    def podium(self) -> tuple[int, int, int]:
        return (self.p1, self.p2, self.p3)


@dataclass(frozen=True)
class Outcome:
    podium: tuple[int, ...]                 # drivers in P1, P2, P3 (fewer if not classified)
    pole: int | None = None
    safety_car: bool | None = None          # None: not known (yet)


@dataclass
class Score:
    total: int = 0
    podium: int = 0                         # podium points only (what the AI is compared on)
    exact: int = 0
    on_podium: int = 0
    perfect: bool = False
    bold: list[int] = field(default_factory=list)
    pole: bool | None = None
    safety_car: bool | None = None
    joker: bool = False
    winner_right: bool = False

    def as_dict(self) -> dict:
        return {"total": self.total, "podium_points": self.podium, "exact": self.exact, "on_podium": self.on_podium,
                "perfect": self.perfect, "bold_calls": self.bold, "pole_right": self.pole,
                "safety_car_right": self.safety_car, "joker": self.joker, "winner_right": self.winner_right}


def score_pick(pick: Pick, outcome: Outcome, podium_chance: dict[int, float] | None = None) -> Score:
    """Points for one pick against the race's outcome (see the module docstring)."""
    s = Score(joker=pick.joker)
    actual = list(outcome.podium)
    for place, driver in enumerate(pick.podium):
        if place < len(actual) and actual[place] == driver:
            s.exact += 1
            s.podium += EXACT
        elif driver in actual:
            s.on_podium += 1
            s.podium += ON_PODIUM
        else:
            continue
        chance = (podium_chance or {}).get(driver)
        if chance is not None and chance < BOLD_BELOW:
            s.bold.append(driver)
    s.perfect = len(actual) >= 3 and s.exact == 3
    s.winner_right = bool(actual) and pick.p1 == actual[0]
    total = s.podium + (PERFECT if s.perfect else 0) + BOLD * len(s.bold)
    if pick.pole is not None and outcome.pole is not None:
        s.pole = pick.pole == outcome.pole
        total += POLE if s.pole else 0
    if pick.safety_car is not None and outcome.safety_car is not None:
        s.safety_car = pick.safety_car == outcome.safety_car
        total += SAFETY_CAR if s.safety_car else 0
    s.total = total * (2 if pick.joker else 1)
    return s


def ai_pick(win_chances: dict[int, float]) -> Pick | None:
    """The AI's podium: the model's three most likely winners, in order."""
    order = sorted(win_chances, key=lambda d: (-win_chances[d], d))
    return Pick(order[0], order[1], order[2]) if len(order) >= 3 else None


@dataclass(frozen=True)
class RaceRecord:
    """One scored race of a player's season."""
    race_id: int
    round: int
    track: str
    pick: Pick
    score: Score
    ai_podium_points: int | None            # the AI's podium points that race, if it played


BADGES = {
    "first_pick": "First pick: played a race",
    "winner": "Called it: picked the winner",
    "perfect": "Perfect podium: all three in the right place",
    "bold": "Bold caller: a podium driver the model gave under 20%",
    "streak3": "Hat-trick: picked the winner three races running",
    "beat_ai": "Beat the AI: more podium points than the model over the season",
    "joker": "Joker played well: a doubled race worth 30 or more",
}


def badges(records: list[RaceRecord]) -> list[str]:
    """Badges earned over a season (keys of BADGES), in BADGES order."""
    got: set[str] = set()
    if records:
        got.add("first_pick")
    streak = 0
    for r in sorted(records, key=lambda r: r.round):
        streak = streak + 1 if r.score.winner_right else 0
        if r.score.winner_right:
            got.add("winner")
        if streak >= 3:
            got.add("streak3")
        if r.score.perfect:
            got.add("perfect")
        if r.score.bold:
            got.add("bold")
        if r.score.joker and r.score.total >= 30:
            got.add("joker")
    played_ai = [r for r in records if r.ai_podium_points is not None]
    if played_ai and sum(r.score.podium for r in played_ai) > sum(r.ai_podium_points for r in played_ai):
        got.add("beat_ai")
    return [b for b in BADGES if b in got]


def wrapped(records: list[RaceRecord], names: dict[int, str]) -> dict:
    """A season in numbers, for the shareable Wrapped page."""
    if not records:
        return {"races": 0}
    by_points = sorted(records, key=lambda r: (-r.score.total, r.round))
    worst = sorted(records, key=lambda r: (r.score.total, r.round))[0]
    picked: dict[int, int] = {}
    for r in records:
        for d in r.pick.podium:
            picked[d] = picked.get(d, 0) + 1
    favourite = max(picked, key=lambda d: (picked[d], -d))
    vs_ai = [r for r in records if r.ai_podium_points is not None]
    return {
        "races": len(records),
        "points": sum(r.score.total for r in records),
        "winners_called": sum(1 for r in records if r.score.winner_right),
        "podium_drivers_right": sum(r.score.exact + r.score.on_podium for r in records),
        "podium_drivers_picked": 3 * len(records),
        "perfect_podiums": sum(1 for r in records if r.score.perfect),
        "bold_calls": sum(len(r.score.bold) for r in records),
        "best_race": {"race_id": by_points[0].race_id, "track": by_points[0].track, "points": by_points[0].score.total},
        "worst_race": {"race_id": worst.race_id, "track": worst.track, "points": worst.score.total},
        "favourite_driver": {"driver_id": favourite, "name": names.get(favourite), "picked": picked[favourite]},
        "vs_ai": {"races": len(vs_ai), "won": sum(1 for r in vs_ai if r.score.podium > r.ai_podium_points),
                  "drawn": sum(1 for r in vs_ai if r.score.podium == r.ai_podium_points),
                  "you": sum(r.score.podium for r in vs_ai), "ai": sum(r.ai_podium_points for r in vs_ai)},
        "badges": badges(records),
    }


def crowd(picks: Iterable[Pick]) -> dict:
    """What the players picked: share choosing each driver to win, and to be on the podium."""
    picks = list(picks)
    n = len(picks)
    win: dict[int, int] = {}
    podium: dict[int, int] = {}
    for p in picks:
        win[p.p1] = win.get(p.p1, 0) + 1
        for d in p.podium:
            podium[d] = podium.get(d, 0) + 1
    order = sorted(podium, key=lambda d: (-podium[d], -win.get(d, 0), d))
    return {"players": n, "drivers": [{"driver_id": d, "win_share": round(win.get(d, 0) / n, 3),
                                       "podium_share": round(podium[d] / n, 3)} for d in order]}
