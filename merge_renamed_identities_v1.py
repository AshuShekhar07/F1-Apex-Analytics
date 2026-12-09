"""Merge teams and drivers created a second time under Jolpica's names.

From 2026 R19 on, F1's timing archive refused FastF1 and the results came from Jolpica, whose
names differ: "Red Bull" (Red Bull Racing), "RB F1 Team" (Racing Bulls), "Alpine F1 Team"
(Alpine), "Cadillac F1 Team" (Cadillac), "Andrea Kimi Antonelli" (Kimi Antonelli). The loader
matched on names, so each became a new team or driver and the 2026 standings were split
(Antonelli's points under two drivers, Red Bull's under two teams).

A renamed copy is recognised by its car numbers, within one season:

  team    every car number it entered (that was entered before in the season) belonged, in
          the latest earlier race, to one other team; that team has no entry from the copy's
          first race on; the copy has no entry in an earlier season; and the names are two
          spellings of one team (driver_names.similar_team_names: not 2018's Racing Point
          Force India, a new team that replaced Force India and started from zero points)
  driver  the same, for a single car number, and the surname is the same

The copy is merged into the original (merge_duplicate_drivers_v1.merge_driver for drivers:
entries, laps, results and every table pointing at drivers.id; for teams every column pointing
at teams.id), the title projections (championship_projections, season_predictions) are
repointed, and the copy is deleted. The season's title projections from the first merged race
on are then deleted and computed again from the corrected data
(championship_projection_v1 --all-rounds). Dry run by default; --apply runs the merge in one
transaction. backfill_history.py now applies the same rule before creating a team or driver.

    python merge_renamed_identities_v1.py
    python merge_renamed_identities_v1.py --apply
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections import defaultdict
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from driver_names import same_person, similar_team_names

ENTITY_TABLES = {   # table -> (kind column, kinds that hold drivers, kinds that hold teams)
    "championship_projections": ("kind", ("drivers",), ("constructors",)),
    "season_predictions": ("prediction_type", ("wdc", "next_race"), ("constructors",)),
}


def season_entries(db: Any) -> list[dict]:
    return [dict(r) for r in db.execute(text("""
        SELECT r.season_year AS season, r.round_number AS round, re.car_number AS car,
               re.team_id, tm.name AS team, re.driver_id, d.name AS driver
        FROM race_entries re JOIN races r ON r.id = re.race_id
        JOIN drivers d ON d.id = re.driver_id LEFT JOIN teams tm ON tm.id = re.team_id
        WHERE re.car_number IS NOT NULL
    """)).mappings()]


def renamed(entries: list[dict], key: str, name: str, single_car: bool) -> list[dict]:
    """Copies of a team (key='team_id') or driver (key='driver_id'): see the module docstring."""
    first_season: dict[int, int] = {}
    by_season: dict[int, list[dict]] = defaultdict(list)
    for e in entries:
        if e[key] is None:
            continue
        first_season[e[key]] = min(first_season.get(e[key], e["season"]), e["season"])
        by_season[e["season"]].append(e)
    found = []
    for season, rows in by_season.items():
        first_round: dict[int, int] = {}
        last_round: dict[int, int] = {}
        cars: dict[int, set[int]] = defaultdict(set)
        names: dict[int, str] = {}
        holder: dict[tuple[int, int], tuple[int, int]] = {}         # (car, round) -> (holder id, round)
        for e in rows:
            k = e[key]
            if k is None:
                continue
            first_round[k] = min(first_round.get(k, e["round"]), e["round"])
            last_round[k] = max(last_round.get(k, e["round"]), e["round"])
            cars[k].add(e["car"])
            names[k] = e[name]
            holder[(e["car"], e["round"])] = (k, e["round"])
        for copy, start in first_round.items():
            if first_season[copy] < season or (single_car and len(cars[copy]) != 1):
                continue
            before = set()
            for car in cars[copy]:
                earlier = [(r, k) for (c, r), (k, _) in holder.items() if c == car and r < start]
                if earlier:
                    before.add(max(earlier)[1])
            if len(before) != 1:
                continue
            original = before.pop()
            if original == copy or last_round[original] >= start:
                continue
            if key == "driver_id" and not same_person(names[original], names[copy]):
                continue
            if key == "team_id" and not similar_team_names(names[original], names[copy]):
                continue                                  # another team took over the cars
            found.append({"season": season, "copy": copy, "copy_name": names[copy], "original": original,
                          "original_name": names[original], "from_round": start})
    return sorted(found, key=lambda f: (f["season"], f["from_round"], f["copy"]))


def repoint_entities(db: Any, kind: str, copy: int, original: int, log: list[str]) -> None:
    for table, (kind_column, driver_kinds, team_kinds) in ENTITY_TABLES.items():
        if not db.execute(text("SELECT to_regclass(:t) IS NOT NULL"), {"t": table}).scalar():
            continue
        kinds = list(driver_kinds if kind == "driver" else team_kinds)
        n = db.execute(text(f'SELECT COUNT(*) FROM "{table}" WHERE entity_id = :c AND "{kind_column}" = ANY(:k)'),
                       {"c": copy, "k": kinds}).scalar()
        if not n:
            continue
        try:
            with db.begin_nested():
                db.execute(text(f'UPDATE "{table}" SET entity_id = :o WHERE entity_id = :c AND "{kind_column}" = ANY(:k)'),
                           {"o": original, "c": copy, "k": kinds})
            log.append(f"    {table}: {n} rows repointed")
        except Exception:                      # unique clash: the original already has these rows
            db.execute(text(f'DELETE FROM "{table}" WHERE entity_id = :c AND "{kind_column}" = ANY(:k)'),
                       {"c": copy, "k": kinds})
            log.append(f"    {table}: {n} rows dropped (the original already has them)")


def merge_team(db: Any, copy: int, original: int, log: list[str]) -> None:
    from merge_duplicate_drivers_v1 import referencing

    for table, column in referencing(db, "teams", "team_id"):
        n = db.execute(text(f'UPDATE "{table}" SET "{column}" = :o WHERE "{column}" = :c'),
                       {"o": original, "c": copy}).rowcount
        if n:
            log.append(f"    {table}.{column}: {n} rows repointed")
    repoint_entities(db, "team", copy, original, log)
    db.execute(text("DELETE FROM teams WHERE id = :c"), {"c": copy})


def merge_driver_copy(db: Any, copy: int, original: int, log: list[str]) -> None:
    from merge_duplicate_drivers_v1 import merge_driver

    repoint_entities(db, "driver", copy, original, log)
    merge_driver(db, copy, original, log)


def reset_projections(db: Any, merges: list[dict]) -> dict[int, int]:
    """Delete each affected season's title projections from the first merged race on;
    {season: first round}."""
    first: dict[int, int] = {}
    for m in merges:
        first[m["season"]] = min(first.get(m["season"], m["from_round"]), m["from_round"])
    if db.execute(text("SELECT to_regclass('championship_projections') IS NOT NULL")).scalar():
        for season, rnd in first.items():
            db.execute(text("DELETE FROM championship_projections WHERE season_year = :s AND after_round >= :r"),
                       {"s": season, "r": rnd})
    return first


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as db:
        tx = db.begin()
        entries = season_entries(db)
        teams = renamed(entries, "team_id", "team", single_car=False)
        drivers = renamed(entries, "driver_id", "driver", single_car=True)
        if not teams and not drivers:
            tx.rollback()
            print("no renamed teams or drivers")
            return 0
        for kind, found, merge in (("team", teams, merge_team), ("driver", drivers, merge_driver_copy)):
            for f in found:
                log: list[str] = []
                merge(db, f["copy"], f["original"], log)
                print(f"{f['season']} from R{f['from_round']}: {kind} {f['copy']} {f['copy_name']!r} -> "
                      f"{f['original']} {f['original_name']!r}")
                print("\n".join(log))
        seasons = reset_projections(db, teams + drivers)
        for season, rnd in seasons.items():
            print(f"{season}: title projections from round {rnd} on deleted, to be computed again")
        if not args.apply:
            tx.rollback()
            print("dry run: nothing changed (--apply to merge)")
            return 0
        tx.commit()
    for season in seasons:
        code = subprocess.call([sys.executable, "-u", "championship_projection_v1.py", "--season", str(season),
                                "--all-rounds"])
        print(f"{season}: title projections {'computed again' if code == 0 else f'FAILED (exit {code})'}")
    print("applied")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
