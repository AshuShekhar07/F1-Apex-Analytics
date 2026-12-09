"""How close OpenF1 comes to the FastF1 data already stored: read-only, race by race.

openf1_fill_v1.py fills races that FastF1 can no longer load from OpenF1, with FastF1's rules.
This measures that on races FastF1 did load: for each race whose Grand Prix has FastF1 laps
(no OpenF1 status intervals), it builds the rows openf1_fill_v1 would write and compares them
with the stored ones, on the laps both have:

  laps      lap time (share within 0.01 s), compound, tyre life, position at the end of the
            lap, pit-in and pit-out laps, track status (exact, and green-only laps)
  quali     Q1 / Q2 / Q3 times within 0.01 s
  race      Safety Car / VSC / red-flag counts against races.* (FastF1's status sample counts)
  weather   race averages (air, track, humidity, wind) and rain against session_weather
  stops     pit stops on the same lap, and pit-lane time within 0.5 s, against
            race_strategy_pit_stops (FastF1)

It also lists teams and drivers that merge_renamed_identities_v1 would merge. Nothing is written.

    python openf1_check_v1.py --season 2026
    python openf1_check_v1.py --season 2025 --season 2026
"""

from __future__ import annotations

import argparse
import os
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from openf1_fill_v1 import (
    entries_by_number,
    lap_rows,
    neutralisation_counts,
    pit_visits,
    quali_times,
    status_samples,
    ts,
    weather_summary,
    weekend_sessions,
)


def share(pairs: list[tuple[Any, Any]], same=lambda a, b: a == b) -> tuple[int, int]:
    """(agreeing, compared) over pairs where both values are known."""
    known = [(a, b) for a, b in pairs if a is not None and b is not None]
    return sum(1 for a, b in known if same(a, b)), len(known)


def close(tolerance: float):
    return lambda a, b: abs(float(a) - float(b)) <= tolerance


def compare_laps(stored: dict, built: dict) -> dict[str, tuple[int, int]]:
    """stored / built: (entry, lap) -> row dict (laps table columns)."""
    both = [k for k in stored if k in built]
    pairs = lambda col, b_col=None: [(stored[k][col], built[k][b_col or col]) for k in both]
    flag = lambda v: None if v is None else v is not False and v != 0
    return {
        "laps both have": (len(both), max(len(stored), len(built))),
        "lap time": share(pairs("lap_time", "lt"), close(0.01)),
        "compound": share(pairs("tire_compound", "c")),
        "tyre life": share(pairs("tyre_life_laps", "life"), close(0.01)),
        "position": share(pairs("position", "pos")),
        "pit-in lap": share([(stored[k]["pit_in_time_seconds"] is not None, built[k]["pit_in"] is not None) for k in both]),
        "pit-out lap": share([(stored[k]["pit_out_time_seconds"] is not None, built[k]["pit_out"] is not None)
                              for k in both if k[1] > 1]),
        "track status": share(pairs("track_status_code", "status")),
        "green-only lap": share([(stored[k]["track_status_code"] == "1" if stored[k]["track_status_code"] else None,
                                  built[k]["status"] == "1" if built[k]["status"] else None) for k in both]),
        "deleted": share([(flag(stored[k]["is_deleted"]), built[k]["deleted"]) for k in both]),
    }


EXAMPLE_FIELDS = {"compound": ("tire_compound", "c"), "tyre life": ("tyre_life_laps", "life"),
                  "position": ("position", "pos"), "track status": ("track_status_code", "status")}


def examples(stored: dict, built: dict, stats: dict[str, tuple[int, int]], number: dict[int, int], limit: int = 4) -> str:
    """A few disagreeing laps for each field that agrees on fewer than 90% of laps."""
    out = []
    for name, (s_col, b_col) in EXAMPLE_FIELDS.items():
        a, n = stats.get(name, (0, 0))
        if not n or a / n >= 0.9:
            continue
        diff = [(number.get(e), lap, stored[(e, lap)][s_col], built[(e, lap)][b_col]) for (e, lap) in sorted(stored)
                if (e, lap) in built and stored[(e, lap)][s_col] is not None and built[(e, lap)][b_col] is not None
                and str(stored[(e, lap)][s_col]).rstrip("0").rstrip(".") != str(built[(e, lap)][b_col]).rstrip("0").rstrip(".")]
        shown = "; ".join(f"#{c} lap {lap}: stored {sv} OpenF1 {bv}" for c, lap, sv, bv in diff[:limit])
        out.append(f"\n        {name} differs, e.g. {shown}")
    return "".join(out)


def fmt(stats: dict[str, tuple[int, int]]) -> str:
    return ", ".join(f"{name} {a}/{n}" + (f" ({a / n:.0%})" if n else "") for name, (a, n) in stats.items())


def check_race(db: Any, race: dict, sessions: list[dict], fetch, totals: dict) -> str | None:
    weekend = weekend_sessions(sessions, race["race_date"])
    r_session = weekend.get("R")
    if r_session is None:
        return None
    sid = db.execute(text("SELECT id FROM sessions WHERE race_id = :r AND session_type = 'R'"), {"r": race["id"]}).scalar()
    if sid is None or db.execute(text("""SELECT 1 FROM session_track_status_intervals
                                         WHERE session_id = :s AND source = 'openf1' LIMIT 1"""), {"s": sid}).first():
        return None                                           # filled from OpenF1 already: nothing to compare
    stored = {(int(r["race_entry_id"]), int(r["lap_number"])): dict(r) for r in db.execute(text("""
        SELECT race_entry_id, lap_number, lap_time, tire_compound, tyre_life_laps, position, track_status_code,
               pit_in_time_seconds, pit_out_time_seconds, is_deleted
        FROM laps WHERE session_id = :s"""), {"s": sid}).mappings()}
    if not stored:
        return None
    key = r_session["session_key"]
    laps, stints, pits, messages = (fetch(p, session_key=key) for p in ("laps", "stints", "pit", "race_control"))
    entries = entries_by_number(db, race["id"])
    start = ts(r_session["date_start"])
    built = {(r["e"], r["n"]): r for r in lap_rows("R", laps, stints, pits, messages, start, entries, sid)}
    stats = compare_laps(stored, built)

    leader: dict[int, float] = {}
    for l in laps:
        if (s := ts(l.get("date_start"))) is not None:
            leader[int(l["lap_number"])] = min(s, leader.get(int(l["lap_number"]), s))
    counts = neutralisation_counts(status_samples(messages, start, leader))
    stored_counts = (race["safety_car_periods"], race["vsc_periods"], race["red_flags"])
    stats["SC/VSC/red counts"] = (int(counts == stored_counts), 1) if None not in stored_counts else (0, 0)

    w = db.execute(text("SELECT air_temp_avg, track_temp_avg, humidity_avg, wind_speed_avg, rainfall FROM session_weather "
                        "WHERE session_id = :s"), {"s": sid}).first()
    summary = weather_summary(fetch("weather", session_key=key)) if w else None
    if w and summary:
        stats["weather within 1"] = share([(w[0], summary["air"]), (w[1], summary["track"]), (w[2], summary["humidity"]),
                                           (w[3], summary["wind"])], close(1.0))
        stats["rain"] = share([(w[4], summary["rain"])])

    number = {e: n for n, e in entries.items()}
    stored_stops = {(number.get(int(e)), int(lap)): float(t) for e, lap, t in db.execute(text("""
        SELECT race_entry_id, pit_lap, total_pit_lane_seconds FROM race_strategy_pit_stops
        WHERE race_id = :r AND source = 'fastf1'"""), {"r": race["id"]})}
    visits = {(v["car"], v["lap"]): v["lane"] for v in pit_visits(pits)}
    if stored_stops:
        stats["stop on same lap"] = (sum(1 for k in stored_stops if k in visits), len(stored_stops))
        stats["pit-lane time within 0.5 s"] = share([(stored_stops[k], visits.get(k)) for k in stored_stops], close(0.5))

    q = weekend.get("Q")
    qsid = db.execute(text("SELECT id FROM sessions WHERE race_id = :r AND session_type = 'Q'"), {"r": race["id"]}).scalar()
    if q and qsid:
        times = quali_times(fetch("session_result", session_key=q["session_key"]))
        pairs = []
        for e, q1, q2, q3 in db.execute(text("""SELECT race_entry_id, q1_time, q2_time, q3_time FROM qualifying_results
                                                WHERE session_id = :s"""), {"s": qsid}):
            got = times.get(number.get(int(e)))
            if got:
                pairs += [(q1, got[0]), (q2, got[1]), (q3, got[2])]
        stats["quali times"] = share(pairs, close(0.01))

    for name, (a, n) in stats.items():
        ta, tn = totals.get(name, (0, 0))
        totals[name] = (ta + a, tn + n)
    issue = "" if counts == stored_counts else f"  [SC/VSC/red: OpenF1 {counts}, stored {stored_counts}]"
    return fmt(stats) + issue + examples(stored, built, stats, number)


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--season", type=int, action="append", required=True)
    args = parser.parse_args()

    from fetch_starting_grid_v1 import _get, season_sessions
    from merge_renamed_identities_v1 import renamed, season_entries

    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.connect() as db:
        entries = season_entries(db)
        print("TEAMS AND DRIVERS merge_renamed_identities_v1 WOULD MERGE")
        for kind, found in (("team", renamed(entries, "team_id", "team", single_car=False)),
                            ("driver", renamed(entries, "driver_id", "driver", single_car=True))):
            for f in found:
                print(f"  {f['season']} from R{f['from_round']}: {kind} {f['copy']} {f['copy_name']!r} -> "
                      f"{f['original']} {f['original_name']!r}")
        for season in args.season:
            sessions = season_sessions(season)
            races = [dict(r) for r in db.execute(text("""
                SELECT r.id, r.round_number, r.race_date, r.safety_car_periods, r.vsc_periods, r.red_flags, t.name AS track
                FROM races r JOIN tracks t ON t.id = r.track_id
                WHERE r.season_year = :y AND r.race_date < CURRENT_DATE ORDER BY r.round_number"""), {"y": season}).mappings()]
            print(f"\nOPENF1 vs STORED FASTF1 DATA {season}")
            totals: dict[str, tuple[int, int]] = {}
            for race in races:
                try:
                    line = check_race(db, race, sessions, _get, totals)
                except Exception as exc:                     # one race never stops the rest
                    line = f"FAILED {type(exc).__name__}: {exc}"
                if line:
                    print(f"  R{race['round_number']:<2} {race['track']:<20} {line}")
            print(f"  ALL {season}: {fmt(totals)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
