"""Each race weekend's session start times (UTC) into race_schedule, so the prediction game locks
picks when Grand Prix qualifying starts (app/routers/game.py). Nothing here is read by the models.

Times come from FastF1's event calendar (its own published schedule, which needs no F1 TV login);
for a weekend it has no time for, from OpenF1's session list. Only races already in the database
are scheduled (backfill_history creates them from the same calendar). Times are rewritten each
run, so a moved session is followed.

    python store_schedule_v1.py --season 2027
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

from openf1_fill_v1 import SESSION_CODES, weekend_sessions

MIGRATION = Path(__file__).resolve().parent / "migration_prediction_game_v1.sql"


def utc(value: Any) -> datetime | None:
    """A naive UTC datetime from a pandas Timestamp, datetime or ISO string; None when missing."""
    if value is None or str(value) in ("NaT", "nan", ""):
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def fastf1_times(events: Iterable[dict]) -> dict[int, dict[str, datetime]]:
    """round -> {session code: start (UTC)} from FastF1 schedule rows (Session1..5, *DateUtc)."""
    out: dict[int, dict[str, datetime]] = {}
    for event in events:
        rnd = int(event.get("RoundNumber") or 0)
        if rnd <= 0:
            continue
        for n in range(1, 6):
            code = SESSION_CODES.get(str(event.get(f"Session{n}")))
            start = utc(event.get(f"Session{n}DateUtc"))
            if code and start is not None:
                out.setdefault(rnd, {})[code] = start
    return out


def openf1_times(sessions: list[dict], race_date: date) -> dict[str, datetime]:
    """{session code: start (UTC)} of the OpenF1 weekend whose Grand Prix is nearest race_date."""
    return {code: start for code, s in weekend_sessions(sessions, race_date).items()
            if (start := utc(s.get("date_start"))) is not None}


def schedule_rows(races: list[dict], by_round: dict[int, dict[str, datetime]],
                  openf1: Callable[[date], dict[str, datetime]] | None) -> list[dict]:
    """race_schedule rows: FastF1's times, and OpenF1's for a weekend FastF1 has no qualifying
    time for (OpenF1 is only asked then)."""
    rows = []
    for race in races:
        times, source = by_round.get(race["round_number"], {}), "fastf1"
        if "Q" not in times and openf1 is not None:
            times, source = openf1(race["race_date"]), "openf1"
        rows += [{"r": race["id"], "t": code, "s": start, "src": source} for code, start in sorted(times.items())]
    return rows


def _fastf1_events(season: int) -> list[dict]:
    try:
        import fastf1

        from fastf1_cache import fastf1_cache_dir

        fastf1.Cache.enable_cache(fastf1_cache_dir())
        return [row.to_dict() for _, row in fastf1.get_event_schedule(season, include_testing=False).iterrows()]
    except Exception as exc:          # the calendar could not be read: OpenF1 alone
        print(f"FastF1 calendar for {season} unavailable ({exc}); using OpenF1")
        return []


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--season", type=int, default=date.today().year)
    args = parser.parse_args()
    load_dotenv()
    engine = create_engine(os.environ["DATABASE_URL"])
    with engine.begin() as db:
        db.execute(text(MIGRATION.read_text()))
        races = [dict(r) for r in db.execute(text(
            "SELECT id, round_number, race_date FROM races WHERE season_year = :y ORDER BY round_number"),
            {"y": args.season}).mappings()]
    if not races:
        print(f"No {args.season} races in the database yet; nothing to schedule.")
        return 0

    openf1_cache: list[dict] | None = None

    def openf1(race_date: date) -> dict[str, datetime]:
        nonlocal openf1_cache
        if openf1_cache is None:
            from fetch_starting_grid_v1 import season_sessions
            try:
                openf1_cache = season_sessions(args.season)
            except Exception as exc:
                print(f"OpenF1 sessions for {args.season} unavailable ({exc})")
                openf1_cache = []
        return openf1_times(openf1_cache, race_date)

    rows = schedule_rows(races, fastf1_times(_fastf1_events(args.season)), openf1)
    with engine.begin() as db:
        for row in rows:
            db.execute(text("""
                INSERT INTO race_schedule (race_id, session_type, start_utc, source) VALUES (:r, :t, :s, :src)
                ON CONFLICT (race_id, session_type) DO UPDATE SET start_utc = EXCLUDED.start_utc, source = EXCLUDED.source
            """), row)
    with_q = {r["r"] for r in rows if r["t"] == "Q"}
    print(f"{args.season}: {len(rows)} session times for {len({r['r'] for r in rows})} of {len(races)} races; "
          f"qualifying time known for {len(with_q)}")
    missing = [r["round_number"] for r in races if r["id"] not in with_q]
    if missing:
        print(f"  no qualifying time for round(s) {missing}: picks lock at 00:00 UTC the day before the race")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
