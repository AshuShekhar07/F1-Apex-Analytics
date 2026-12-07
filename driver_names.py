"""One rule for "is this the same driver name?", shared by every loader.

FastF1 has switched between plain and accented spellings over time ("Sergio Perez" /
"Sergio Pérez", "Nico Hulkenberg" / "Nico Hülkenberg"). Matching on the exact string
created duplicate drivers, so names are compared after removing accents, case and
repeated spaces. The spelling already stored in the database is kept.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from sqlalchemy import text


def normalise_name(name: str | None) -> str:
    decomposed = unicodedata.normalize("NFKD", name or "")
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(plain.casefold().split())


def find_driver_id(conn: Any, name: str | None) -> int | None:
    """Existing driver whose name matches ignoring accents/case (lowest id if several)."""
    key = normalise_name(name)
    if not key:
        return None
    matches = [int(i) for i, n in conn.execute(text("SELECT id, name FROM drivers ORDER BY id"))
               if normalise_name(n) == key]
    return matches[0] if matches else None


def canonical_driver_name(conn: Any, name: str | None) -> str | None:
    """The spelling stored in the database for this driver, or the given name if new."""
    driver_id = find_driver_id(conn, name)
    if driver_id is None:
        return name
    return conn.execute(text("SELECT name FROM drivers WHERE id = :i"), {"i": driver_id}).scalar()


# When F1's timing archive refuses (since October 2026), FastF1 takes results from Jolpica,
# which names teams and drivers its own way ("Red Bull" for "Red Bull Racing", "RB F1 Team"
# for "Racing Bulls", "Andrea Kimi Antonelli" for "Kimi Antonelli"). Matching on the name
# alone created a second team or driver from 2026 R19 on and split the standings, so a name
# that is not known is first checked against the car number's driver and team earlier in the
# same season.

def surname_key(name: str | None) -> str:
    """The last word of the name, compared ignoring accents and case."""
    words = normalise_name(name).split()
    return words[-1] if words else ""


def same_person(a: str | None, b: str | None) -> bool:
    return bool(surname_key(a)) and surname_key(a) == surname_key(b)


GENERIC_TEAM_WORDS = {"f1", "team", "racing", "formula", "one", "scuderia"}


def similar_team_names(a: str | None, b: str | None) -> bool:
    """Two spellings of one team: a shared word other than F1 / Team / Racing ("Red Bull" and
    "Red Bull Racing", "Alpine F1 Team" and "Alpine"), or one is the other's initials ("RB F1
    Team" and "Racing Bulls"). Not a different team that took over the cars mid-season (2018:
    Racing Point Force India replaced Force India and started again from zero points)."""
    words_a, words_b = normalise_name(a).split(), normalise_name(b).split()
    key_a, key_b = set(words_a) - GENERIC_TEAM_WORDS, set(words_b) - GENERIC_TEAM_WORDS
    if key_a & key_b:
        return True
    initials = lambda words: "".join(w[0] for w in words)
    return any(len(w) >= 2 and w in (initials(words_a), initials(words_b)) for w in key_a | key_b)


def season_car_identity(conn: Any, race_id: int, car_number: int | None) -> dict | None:
    """{driver_id, driver_name, team_id} of this car number in the latest earlier race of the
    same season, or None (first race of the season, or a car number not seen yet)."""
    if car_number is None:
        return None
    row = conn.execute(text("""
        SELECT re.driver_id, d.name AS driver_name, re.team_id
        FROM race_entries re
        JOIN races r ON r.id = re.race_id
        JOIN races this ON this.id = :race
        JOIN drivers d ON d.id = re.driver_id
        WHERE r.season_year = this.season_year AND r.round_number < this.round_number
          AND re.car_number = :n
        ORDER BY r.round_number DESC, re.id
        LIMIT 1
    """), {"race": race_id, "n": int(car_number)}).mappings().first()
    return dict(row) if row else None


def known_team_id(conn: Any, name: str | None, race_id: int, car_number: int | None) -> int | None:
    """The team by exact name, else the car number's team earlier in the season when the two
    names are spellings of one team."""
    team_id = conn.execute(text("SELECT id FROM teams WHERE name = :n"), {"n": name}).scalar()
    if team_id is not None:
        return int(team_id)
    earlier = season_car_identity(conn, race_id, car_number)
    if not earlier or earlier["team_id"] is None:
        return None
    earlier_name = conn.execute(text("SELECT name FROM teams WHERE id = :i"), {"i": earlier["team_id"]}).scalar()
    return int(earlier["team_id"]) if similar_team_names(earlier_name, name) else None


def known_driver_id(conn: Any, name: str | None, race_id: int, car_number: int | None) -> int | None:
    """The driver by name (accents and case ignored), else the car number's driver earlier in
    the season when the surname is the same."""
    driver_id = find_driver_id(conn, name)
    if driver_id is not None:
        return driver_id
    earlier = season_car_identity(conn, race_id, car_number)
    return int(earlier["driver_id"]) if earlier and same_person(earlier["driver_name"], name) else None
