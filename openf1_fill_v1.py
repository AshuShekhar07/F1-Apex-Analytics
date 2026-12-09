"""Fill race weekends from OpenF1 where F1's timing archive no longer serves FastF1.

Since mid-October 2026 every file under livetiming.formula1.com/static answers 401 without
an F1 TV login, so FastF1 loads only the results (from Jolpica) and no laps: from 2026 R19
on the races had results but no laps, qualifying times, weather or Safety Car data, and
every lap-based page was empty. OpenF1 (api.openf1.org) republishes the same timing data
free, without an account, for 2023 onwards.

For each weekend of the season, every finished session gets what FastF1 used to give it,
with FastF1's own rules, but only where it is missing (a session that FastF1 loaded keeps
its data, and running this again changes nothing):

  laps          lap and sector times, compound, tyre life (age when fitted + laps since,
                as FastF1), new tyre, speed traps, lap start, pit in / pit out times,
                deleted laps (race control), track status (FastF1's overlap rule) and, in
                races and sprints, the position at the end of each lap (FastF1: the order
                in which the cars completed that lap); only for entries without laps
  qualifying    Q1 / Q2 / Q3 times where none are stored
  weather       session averages and rainfall for FP2, qualifying and the race; the race's
                rain onset lap
  race          Safety Car / VSC / red-flag counts (status changes, as backfill_safety_car
                counted FastF1's samples), status intervals (source 'openf1') and pit stops
                (source 'openf1', with the same outlier filter as FastF1's)
  entries       a weekend without any entries yet (practice before qualifying) takes each
                car number's driver and team from the previous race when OpenF1 names the
                same driver; nobody else is added

Times are seconds from the session's scheduled start (FastF1 used its own session clock;
only differences within a session are used). A session is filled once it is over: a race or
sprint after its chequered flag and an hour past its scheduled end, others 30 minutes after.

    python openf1_fill_v1.py --season 2026            # dry run: what would be filled
    python openf1_fill_v1.py --season 2026 --apply
"""

from __future__ import annotations

import argparse
import math
import os
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from statistics import mean
from typing import Any, Callable, Iterable

from dotenv import load_dotenv
from sqlalchemy import MetaData, create_engine, text

SESSION_CODES = {"Practice 1": "FP1", "Practice 2": "FP2", "Practice 3": "FP3", "Qualifying": "Q",
                 "Sprint Qualifying": "SQ", "Sprint Shootout": "SQ", "Sprint": "S", "Race": "R"}
RACE_LIKE = ("R", "S")
WEATHER_SESSIONS = ("FP2", "Q", "R")       # as backfill_fp2_weather, backfill_quali_weather, backfill_weather
FINAL_AFTER = {"race_like": timedelta(hours=1), "other": timedelta(minutes=30)}
VSC_CLEAR_FALLBACK = 15.0                  # seconds from "VSC ENDING" to green when no TRACK CLEAR follows


# --- pure helpers (tested) -------------------------------------------------------

def ts(value: Any) -> float | None:
    """ISO date from OpenF1 -> Unix seconds."""
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def weekend_sessions(sessions: Iterable[dict], race_date: date, tolerance_days: int = 3) -> dict[str, dict]:
    """DB session code -> OpenF1 session for the weekend whose Grand Prix is nearest race_date."""
    from fetch_starting_grid_v1 import race_session

    sessions = list(sessions)
    race = race_session(sessions, race_date)
    if race is None or abs((datetime.fromisoformat(race["date_start"]).date() - race_date).days) > tolerance_days:
        return {}
    out = {}
    for s in sessions:
        code = SESSION_CODES.get(str(s.get("session_name")))
        if code and s.get("meeting_key") == race.get("meeting_key"):
            out[code] = s
    return out


def lap_ends(laps: Iterable[dict]) -> dict[tuple[int, int], float]:
    """(car, lap) -> when the lap was completed: start + lap time, else the next lap's start."""
    starts = {(int(l["driver_number"]), int(l["lap_number"])): ts(l.get("date_start")) for l in laps}
    out = {}
    for l in laps:
        key = (int(l["driver_number"]), int(l["lap_number"]))
        start, duration = starts[key], _number(l.get("lap_duration"))
        if start is not None and duration is not None:
            out[key] = start + duration
        elif starts.get((key[0], key[1] + 1)) is not None:
            out[key] = starts[(key[0], key[1] + 1)]
    return out


def race_positions(laps: Iterable[dict]) -> dict[tuple[int, int], int]:
    """FastF1's lap position: per lap number, the order in which the cars completed it."""
    by_lap: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for (car, lap), end in lap_ends(list(laps)).items():
        by_lap[lap].append((end, car))
    return {(car, lap): i for lap, done in by_lap.items() for i, (_, car) in enumerate(sorted(done), start=1)}


DRIVE_THROUGH = 1.0      # seconds stationary: below this a pit visit changed no tyres


def tyres(stints: Iterable[dict], last_lap: dict[int, int],
          visits: Iterable[dict] = ()) -> dict[tuple[int, int], tuple[str | None, float | None, bool | None]]:
    """(car, lap) -> (compound, tyre life, new tyre). Tyre life as FastF1: age when fitted plus
    one for each lap of the stint, the first included; an open stint runs to the car's last lap.

    The stints are lined up with the pit visits (pit_visits), which agree with FastF1 on every
    stop while OpenF1's stints do not always (2025-2026 check: tyre life 84-88% the same): a
    stint OpenF1 starts on the lap the car came in starts on the next lap, as FastF1 has it; and
    after a stop with a tyre change (anything but a drive-through) that OpenF1 has no new stint
    for, tyre life and new tyre are unknown until its next stint, not counted on from the old set."""
    in_laps: dict[int, set[int]] = defaultdict(set)
    changes: dict[int, set[int]] = defaultdict(set)
    for v in visits:
        in_laps[v["car"]].add(v["lap"])
        if v.get("stop") is None or v["stop"] >= DRIVE_THROUGH:
            changes[v["car"]].add(v["lap"])
    by_car: dict[int, list[list]] = defaultdict(list)
    for s in stints:
        if s.get("lap_start") is None:
            continue
        car, first = int(s["driver_number"]), int(s["lap_start"])
        last = int(s["lap_end"]) if s.get("lap_end") is not None else last_lap.get(car, first)
        by_car[car].append([first, last, _number(s.get("tyre_age_at_start")), s.get("compound") or None])
    out = {}
    for car, rows in by_car.items():
        rows.sort(key=lambda r: r[0])
        for k in range(1, len(rows)):
            first = rows[k][0]
            if first in in_laps[car] and first - 1 not in in_laps[car] and first < rows[k][1]:
                rows[k][0] = first + 1                  # starts on the out-lap, not the in-lap
                rows[k - 1][1] = max(rows[k - 1][1], first)
        starts = {r[0] for r in rows}
        for first, last, age, compound in rows:
            unknown_from = min((lap + 1 for lap in changes[car] if first <= lap < last and lap + 1 not in starts),
                               default=None)
            for lap in range(first, last + 1):
                known = age is not None and (unknown_from is None or lap < unknown_from)
                out[(car, lap)] = (compound, age + lap - first + 1 if known else None, age == 0 if known else None)
    return out


def pit_visits(pits: Iterable[dict]) -> list[dict]:
    """Pit-lane visits: OpenF1's date is the pit-lane exit (checked against lap boundaries on
    2026 Mexico City: every stop entered about 2.6 s before the timing line) and lane_duration
    the time from entry to exit. Rows without a lane time (cars leaving for the grid) are skipped."""
    out = []
    for p in pits:
        exit_time = ts(p.get("date"))
        lane = _number(p.get("lane_duration") if p.get("lane_duration") is not None else p.get("pit_duration"))
        if exit_time is None or lane is None or lane <= 0 or p.get("lap_number") is None:
            continue
        out.append({"car": int(p["driver_number"]), "lap": int(p["lap_number"]),
                    "pit_in": exit_time - lane, "pit_out": exit_time, "lane": lane,
                    "stop": _number(p.get("stop_duration"))})
    return out


DELETED = re.compile(r"^CAR (\d+) \(\w+\) (?:TIME [\d:.]+ |LAP )DELETED - (.+?) LAP (\d+)\b")
REINSTATED = re.compile(r"^CAR (\d+) \(\w+\) (?:TIME [\d:.]+ |LAP )REINSTATED\b.*?\bLAP (\d+)\b")


def deleted_laps(messages: Iterable[dict]) -> dict[tuple[int, int], str]:
    """(car, lap) -> reason, from race control ('CAR 18 (STR) TIME 1:29.337 DELETED - TRACK
    LIMITS AT TURN 4 LAP 3 15:02:38'); a later REINSTATED message for the lap undoes it."""
    out = {}
    for m in sorted(messages, key=lambda m: ts(m.get("date")) or 0):
        text_ = str(m.get("message") or "")
        if hit := DELETED.match(text_):
            out[(int(hit.group(1)), int(hit.group(3)))] = hit.group(2)
        elif hit := REINSTATED.match(text_):
            out.pop((int(hit.group(1)), int(hit.group(2))), None)
    return out


def _starts(msg: str, *phrases: str) -> bool:
    return any(msg.startswith(p) for p in phrases)


SC_RESTART = ("RACE WILL START BEHIND THE SAFETY CAR", "RACE WILL RESUME BEHIND THE SAFETY CAR",
              "RESTART BEHIND THE SAFETY CAR")
RACING_PACE = 1.10        # a leader lap within 10% of the race's median leader lap is a racing lap


def status_samples(messages: Iterable[dict], start: float, leader_lap_starts: dict[int, float]) -> list[tuple[float, str]]:
    """FastF1's track status (1 clear, 2 yellow, 4 SC, 5 red flag, 6 VSC, 7 VSC ending) as
    (time, code) changes, rebuilt from race control. Messages count only when they start with
    the phrase (a stewards' note such as '... RED FLAG INFRINGEMENT' is not a red flag). A
    stopped start ('STARTING PROCEDURE SUSPENDED') is a red flag, as FastF1 had it. The Safety
    Car ends when the leader next starts a lap after 'SAFETY CAR IN THIS LAP' (or 'SAFETY CAR
    LIGHTS OFF'), else when the leader is back at racing pace. After a red flag the race
    restarts behind the Safety Car when race control says so ('RACE WILL START BEHIND THE SAFETY
    CAR') or when the Safety Car is called in before another is deployed. The Safety Car's
    lights coming on before a restart do not tell: 2026 Monaco, Zandvoort and Monza all had them
    and a standing start, and FastF1 counted a Safety Car only at Monaco (checked against FastF1
    on every 2025-2026 race it loaded)."""
    messages = sorted((m for m in messages if ts(m.get("date")) is not None), key=lambda m: ts(m["date"]))
    texts = [str(m.get("message") or "").upper() for m in messages]
    leader = sorted(leader_lap_starts.values())

    def next_lap_start(t: float) -> float | None:
        return next((s for s in leader if s > t), None)

    def racing_again(t: float) -> float | None:
        """Start of the first leader lap after t run at racing pace."""
        laps = [(a, b - a) for a, b in zip(leader, leader[1:], strict=False)]
        if not laps:
            return None
        typical = sorted(d for _, d in laps)[len(laps) // 2]
        return next((a for a, d in laps if a > t and d <= RACING_PACE * typical), None)

    events: list[tuple[float, int, str, Any]] = []      # (time, order, kind, value)
    stop_index = None
    for i, (m, msg) in enumerate(zip(messages, texts, strict=True)):
        t = ts(m["date"])
        flag, scope = str(m.get("flag") or "").upper(), str(m.get("scope") or "").upper()
        if _starts(msg, "VSC DEPLOYED", "VIRTUAL SAFETY CAR DEPLOYED"):
            events.append((t, i, "neutral", "VSC"))
        elif _starts(msg, "VSC ENDING", "VIRTUAL SAFETY CAR ENDING"):
            events.append((t, i, "neutral", "VSC_ENDING"))
            clear = next((ts(n["date"]) for n in messages if ts(n["date"]) > t
                          and str(n.get("scope") or "").upper() == "TRACK"
                          and str(n.get("flag") or "").upper() in ("CLEAR", "GREEN")
                          and ts(n["date"]) - t <= 60), None)
            events.append((clear if clear is not None else t + VSC_CLEAR_FALLBACK, i, "neutral_end", "VSC_ENDING"))
        elif _starts(msg, "SAFETY CAR DEPLOYED"):
            events.append((t, i, "neutral", "SC"))
        elif _starts(msg, "SAFETY CAR IN THIS LAP", "SAFETY CAR LIGHTS OFF"):
            if (restart := next_lap_start(t)) is not None:
                events.append((restart, i, "neutral_end", "SC"))
        elif _starts(msg, "RED FLAG", "STARTING PROCEDURE SUSPENDED") or flag == "RED":
            stop_index = i
            events.append((t, i, "neutral", "RED"))
        elif m.get("category") == "SessionStatus" and "STARTED" in msg:
            since_stop = texts[stop_index + 1:i] if stop_index is not None else []
            sc_next = next((x for x in texts[i + 1:] if _starts(x, "SAFETY CAR DEPLOYED", "SAFETY CAR IN THIS LAP")), "")
            behind_sc = any(_starts(x, *SC_RESTART) for x in since_stop) or sc_next.startswith("SAFETY CAR IN THIS LAP")
            events.append((t, i, "restart", "SC" if behind_sc else None))
        elif scope == "SECTOR" and flag in ("YELLOW", "DOUBLE YELLOW"):
            events.append((t, i, "yellow", m.get("sector")))
        elif scope == "SECTOR" and flag == "CLEAR":
            events.append((t, i, "clear", m.get("sector")))
        elif scope == "TRACK" and flag in ("CLEAR", "GREEN"):
            events.append((t, i, "clear_all", None))
        elif scope == "TRACK" and flag in ("YELLOW", "DOUBLE YELLOW"):
            events.append((t, i, "yellow", "track"))

    # a Safety Car period that race control never ends: over when the leader is at racing pace
    events.sort(key=lambda e: (e[0], e[1]))
    for t, i, kind, value in list(events):
        if value != "SC" or kind not in ("neutral", "restart"):
            continue
        later = [e for e in events if e[0] > t or (e[0] == t and e[1] > i)]
        nxt = next((e for e in later if e[2] in ("neutral", "restart") or (e[2] == "neutral_end" and e[3] == "SC")), None)
        if nxt is None or nxt[2] != "neutral_end":
            end = racing_again(t)
            if end is not None and (nxt is None or end < nxt[0]):
                events.append((end, i, "neutral_end", "SC"))
    events.sort(key=lambda e: (e[0], e[1]))

    neutral: str | None = None
    yellow: set = set()
    samples = [(start, "1")]
    for t, _, kind, value in events:
        if kind == "neutral":
            if not (value == "VSC_ENDING" and neutral != "VSC"):
                neutral = value
        elif kind == "neutral_end" and neutral == value:
            neutral = None
        elif kind == "restart" and neutral == "RED":
            neutral = value
        elif kind == "yellow":
            yellow.add(value)
        elif kind == "clear":
            yellow.discard(value)
        elif kind == "clear_all":
            yellow.clear()
        code = {"SC": "4", "RED": "5", "VSC": "6", "VSC_ENDING": "7"}.get(neutral) or ("2" if yellow else "1")
        t = max(t, start)
        if samples[-1][0] == t:                       # several changes at one moment: the last one holds
            samples[-1] = (t, code)
            if len(samples) > 1 and samples[-2][1] == code:
                samples.pop()
        elif code != samples[-1][1]:
            samples.append((t, code))
    return samples


def lap_status(lap_start: float | None, lap_end: float | None, samples: list[tuple[float, str]]) -> str | None:
    """FastF1's per-lap TrackStatus: every status active while the lap ran, in order of first
    appearance (a lap ends or starts within a status, or contains it)."""
    if lap_start is None and lap_end is None:
        return None
    out = ""
    for i, (t, code) in enumerate(samples):
        next_t = samples[i + 1][0] if i + 1 < len(samples) else None
        if next_t is None:
            hit = lap_end is not None and t <= lap_end
        else:
            hit = ((lap_end is not None and t <= lap_end <= next_t)
                   or (lap_start is not None and t <= lap_start <= next_t)
                   or (lap_start is not None and lap_end is not None and lap_start <= t and next_t <= lap_end))
        if hit and code not in out:
            out += code
    return out or None


def neutralisation_counts(samples: list[tuple[float, str]]) -> tuple[int, int, int]:
    """(Safety Car, VSC, red flag) counts: changes into status 4, 6 and 5."""
    codes = [code for _, code in samples]
    return codes.count("4"), codes.count("6"), codes.count("5")


def status_intervals(samples: list[tuple[float, str]], start: float) -> list[dict]:
    """Status intervals on the session clock (seconds from the scheduled start)."""
    from backfill_fastf1_enrichment_v1 import TRACK_STATUS_NAMES

    out = []
    for i, (t, code) in enumerate(samples):
        end = samples[i + 1][0] if i + 1 < len(samples) else None
        out.append({"start": round(t - start, 3), "end": None if end is None else round(end - start, 3),
                    "status_code": code, "status_name": TRACK_STATUS_NAMES.get(code, "UNKNOWN")})
    return out


def weather_summary(rows: Iterable[dict]) -> dict | None:
    """Session averages as backfill_weather stores them (rounded to 0.1), and rain at any time."""
    rows = list(rows)

    def avg(key):
        values = [v for r in rows if (v := _number(r.get(key))) is not None]
        return round(mean(values), 1) if values else None

    if not rows:
        return None
    return {"air": avg("air_temperature"), "track": avg("track_temperature"), "humidity": avg("humidity"),
            "wind": avg("wind_speed"), "rain": any((_number(r.get("rainfall")) or 0) > 0 for r in rows)}


def rain_onset_lap(weather: Iterable[dict], laps: Iterable[dict]) -> int | None:
    """First race lap whose average completion time (over the cars that completed it) is at or
    after the first rain sample; rain before the start is lap 1, rain after the last lap is the
    last lap. (backfill_rain_onset compared FastF1's session clock with race time.)"""
    rain = [t for w in weather if (_number(w.get("rainfall")) or 0) > 0 and (t := ts(w.get("date"))) is not None]
    if not rain:
        return None
    onset = min(rain)
    by_lap: dict[int, list[float]] = defaultdict(list)
    for (_, lap), end in lap_ends(list(laps)).items():
        by_lap[lap].append(end)
    if not by_lap:
        return None
    for lap in sorted(by_lap):
        if mean(by_lap[lap]) >= onset:
            return lap
    return max(by_lap)


def quali_times(results: Iterable[dict]) -> dict[int, tuple[float | None, float | None, float | None, int | None]]:
    """car -> (Q1, Q2, Q3, position) from OpenF1 session_result (duration is [Q1, Q2, Q3])."""
    out = {}
    for r in results:
        if r.get("driver_number") is None:
            continue
        parts = r.get("duration")
        parts = list(parts) if isinstance(parts, list) else [parts]
        parts = [_number(p) for p in parts] + [None, None, None]
        position = r.get("position")                      # can be text, e.g. "RT"
        out[int(r["driver_number"])] = (parts[0], parts[1], parts[2],
                                        int(position) if str(position).isdigit() else None)
    return out


def lap_rows(code: str, laps: list[dict], stints: list[dict], pits: list[dict], messages: list[dict],
             start: float, entries: dict[int, int], session_id: int) -> list[dict]:
    """Rows for the laps table, for the cars in `entries` (car number -> race entry)."""
    last_lap: dict[int, int] = {}
    for l in laps:
        car = int(l["driver_number"])
        last_lap[car] = max(last_lap.get(car, 0), int(l["lap_number"]))
    visits = pit_visits(pits)
    tyre = tyres(stints, last_lap, visits)
    ends = lap_ends(laps)
    positions = race_positions(laps) if code in RACE_LIKE else {}
    leader_starts: dict[int, float] = {}
    for l in laps:
        if (s := ts(l.get("date_start"))) is not None:
            leader_starts[int(l["lap_number"])] = min(s, leader_starts.get(int(l["lap_number"]), s))
    samples = status_samples(messages, start, leader_starts)
    deleted = deleted_laps(messages)
    pit_in, pit_out = {}, {}
    for v in visits:
        pit_in[(v["car"], v["lap"])] = v["pit_in"]
        pit_out[(v["car"], v["lap"] + 1)] = v["pit_out"]

    rel = lambda t: None if t is None else round(t - start, 3)
    rows = []
    for l in laps:
        car, n = int(l["driver_number"]), int(l["lap_number"])
        if car not in entries:
            continue
        compound, life, fresh = tyre.get((car, n), (None, None, None))
        lap_start = ts(l.get("date_start"))
        if lap_start is None and (car, n) in pit_out:          # FastF1: missing lap start = pit exit
            lap_start = pit_out[(car, n)]
        position = positions.get((car, n))
        rows.append({
            "s": session_id, "e": entries[car], "n": n,
            "lt": _number(l.get("lap_duration")),
            "s1": _number(l.get("duration_sector_1")), "s2": _number(l.get("duration_sector_2")),
            "s3": _number(l.get("duration_sector_3")), "c": compound,
            "start": rel(lap_start), "i1": _number(l.get("i1_speed")), "i2": _number(l.get("i2_speed")),
            "st": _number(l.get("st_speed")), "life": life, "fresh": fresh,
            "status": lap_status(lap_start, ends.get((car, n)), samples),
            "pos": position, "deleted": (car, n) in deleted, "reason": deleted.get((car, n)),
            "pit_in": rel(pit_in.get((car, n))), "pit_out": rel(pit_out.get((car, n))),
        })
    return rows


def same_driver(db_name: str, openf1: dict) -> bool:
    """True when OpenF1 names the driver the database has (accents and case ignored)."""
    def plain(value: Any) -> str:
        value = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z]", "", value.lower())

    last = plain(openf1.get("last_name")) or plain(str(openf1.get("full_name") or "").split(" ")[-1])
    return bool(last) and plain(db_name).endswith(last)


def is_final(session: dict, code: str, messages: list[dict] | None, now: float) -> bool:
    """Over, so OpenF1's data is complete: races and sprints once the chequered flag is shown
    and an hour after the scheduled end; other sessions 30 minutes after it."""
    end = ts(session.get("date_end"))
    if end is None:
        return False
    if code in RACE_LIKE:
        chequered = any("CHEQUERED" in str(m.get("message") or "").upper() for m in (messages or []))
        return chequered and now >= end + FINAL_AFTER["race_like"].total_seconds()
    return now >= end + FINAL_AFTER["other"].total_seconds()


# --- database -------------------------------------------------------------------------

def season_races(db: Any, season: int) -> list[dict]:
    return [dict(r) for r in db.execute(text("""
        SELECT r.id, r.round_number, r.race_date, r.safety_car_periods, t.name AS track
        FROM races r JOIN tracks t ON t.id = r.track_id
        WHERE r.season_year = :y AND r.race_date <= CURRENT_DATE + 3 ORDER BY r.round_number
    """), {"y": season}).mappings()]


def entries_by_number(db: Any, race_id: int) -> dict[int, int]:
    return {int(n): int(e) for n, e in db.execute(text("""
        SELECT car_number, id FROM race_entries WHERE race_id = :r AND car_number IS NOT NULL ORDER BY id DESC
    """), {"r": race_id})}


def seed_entries(db: Any, race_id: int, season: int, round_number: int, drivers: list[dict], apply: bool) -> list[str]:
    """For a weekend without entries: each car number's driver and team from the previous race
    of the season, when OpenF1 names the same driver there."""
    previous = db.execute(text("""
        SELECT re.car_number, re.driver_id, re.team_id, d.name FROM race_entries re
        JOIN races r ON r.id = re.race_id JOIN drivers d ON d.id = re.driver_id
        WHERE r.season_year = :y AND r.round_number = (
            SELECT MAX(r2.round_number) FROM races r2 JOIN race_entries e2 ON e2.race_id = r2.id
            WHERE r2.season_year = :y AND r2.round_number < :n)
    """), {"y": season, "n": round_number}).mappings().all()
    by_number = {int(p["car_number"]): p for p in previous if p["car_number"] is not None}
    added = []
    for d in drivers:
        prev = by_number.get(int(d["driver_number"]))
        if prev is None or not same_driver(prev["name"], d):
            continue
        if apply:
            db.execute(text("""INSERT INTO race_entries (race_id, driver_id, team_id, car_number)
                               VALUES (:r, :d, :t, :c) ON CONFLICT DO NOTHING"""),
                       {"r": race_id, "d": prev["driver_id"], "t": prev["team_id"], "c": int(d["driver_number"])})
        added.append(f"#{d['driver_number']} {prev['name']}")
    return added


def session_id_for(db: Any, race_id: int, code: str, session: dict, apply: bool) -> int | None:
    sid = db.execute(text("SELECT id FROM sessions WHERE race_id = :r AND session_type = :c ORDER BY id LIMIT 1"),
                     {"r": race_id, "c": code}).scalar()
    if sid is None and apply:
        start = datetime.fromtimestamp(ts(session["date_start"]), tz=timezone.utc).replace(tzinfo=None)
        sid = db.execute(text("INSERT INTO sessions (race_id, session_type, start_time) VALUES (:r, :c, :t) RETURNING id"),
                         {"r": race_id, "c": code, "t": start}).scalar()
    return sid


def entries_with_laps(db: Any, session_id: int | None) -> set[int]:
    if session_id is None:
        return set()
    return {int(e) for (e,) in db.execute(text("SELECT DISTINCT race_entry_id FROM laps WHERE session_id = :s"),
                                          {"s": session_id})}


NOT_STARTED = ("did not start", "withdrew", "did not qualify", "excluded")


def needs(db: Any, season: int, race_id: int | None = None) -> dict[tuple[int, str], dict[str, bool]]:
    """(race, session code) -> what the stored session lacks, in one query (no OpenF1 call when
    nothing does): laps (none at all; in a race or sprint, a starter without laps), qualifying
    times (a driver without any), weather. A session not stored yet lacks everything."""
    rows = db.execute(text("""
        SELECT s.race_id, s.session_type,
               NOT EXISTS (SELECT 1 FROM laps l WHERE l.session_id = s.id) AS no_laps,
               s.session_type IN ('R', 'S') AND EXISTS (
                   SELECT 1 FROM race_results rr WHERE rr.session_id = s.id
                     AND NOT (lower(COALESCE(rr.status, '')) = ANY(:ns))
                     AND NOT EXISTS (SELECT 1 FROM laps l WHERE l.session_id = s.id
                                     AND l.race_entry_id = rr.race_entry_id)) AS starter_without_laps,
               s.session_type = 'Q' AND (
                   NOT EXISTS (SELECT 1 FROM qualifying_results q WHERE q.session_id = s.id)
                   OR EXISTS (SELECT 1 FROM qualifying_results q WHERE q.session_id = s.id
                              AND q.q1_time IS NULL AND q.q2_time IS NULL AND q.q3_time IS NULL)) AS quali,
               s.session_type = ANY(:ws) AND NOT EXISTS (
                   SELECT 1 FROM session_weather w WHERE w.session_id = s.id) AS weather
        FROM sessions s JOIN races r ON r.id = s.race_id
        WHERE r.season_year = :y AND (CAST(:r AS INTEGER) IS NULL OR r.id = :r)
    """), {"y": season, "r": race_id, "ns": list(NOT_STARTED), "ws": list(WEATHER_SESSIONS)}).mappings()
    return {(int(r["race_id"]), r["session_type"]): {"laps": r["no_laps"] or r["starter_without_laps"],
                                                     "quali": r["quali"], "weather": r["weather"]} for r in rows}


def need_for(stored: dict[tuple[int, str], dict[str, bool]], race_id: int, code: str) -> dict[str, bool]:
    return stored.get((race_id, code)) or {"laps": True, "quali": code == "Q", "weather": code in WEATHER_SESSIONS}


_TABLES = MetaData()

LAP_COLUMNS = {"s": "session_id", "e": "race_entry_id", "n": "lap_number", "lt": "lap_time", "s1": "sector_1_time",
               "s2": "sector_2_time", "s3": "sector_3_time", "c": "tire_compound", "start": "lap_start_time_seconds",
               "i1": "speed_i1_kmh", "i2": "speed_i2_kmh", "st": "speed_st_kmh", "life": "tyre_life_laps",
               "fresh": "fresh_tyre", "status": "track_status_code", "pos": "position", "deleted": "is_deleted",
               "reason": "deleted_reason", "pit_in": "pit_in_time_seconds", "pit_out": "pit_out_time_seconds"}


def insert_rows(db: Any, table: str, rows: list[dict]) -> None:
    """Many rows in a few statements: SQLAlchemy batches a plain Core INSERT (a text() one, or one
    with ON CONFLICT, goes row by row: an hour against a database on another continent). The
    callers only insert what is missing, so there is no conflict to skip."""
    from sqlalchemy import Table, insert

    if rows:
        if table not in _TABLES.tables:                 # read the table's columns once per run
            Table(table, _TABLES, autoload_with=db)
        db.execute(insert(_TABLES.tables[table]), rows)


def fill_race(db: Any, race: dict, season: int, fetch: Callable[..., list[dict]], sessions: list[dict],
              now: float, apply: bool, stored: dict | None = None) -> list[str]:
    """Fill one weekend; returns what was (or, in a dry run, would be) filled. `stored`: needs()
    for the season (read here for this race when not given)."""
    from race_strategy_pit_ingestion_v1 import PitIngestionConfig, ReconstructedPitStop, filter_pit_stop_outliers

    weekend = {code: s for code, s in weekend_sessions(sessions, race["race_date"]).items()
               if (ts(s.get("date_start")) or now) <= now}
    stored = needs(db, season, race["id"]) if stored is None else stored
    wanted = {code: n for code in weekend if any((n := need_for(stored, race["id"], code)).values())}
    if not wanted:
        return []
    done: list[str] = []
    entries = entries_by_number(db, race["id"])
    if not entries:
        any_key = next(iter(weekend.values()))["session_key"]
        added = seed_entries(db, race["id"], season, race["round_number"], fetch("drivers", session_key=any_key), apply)
        if added:
            done.append(f"entries from the previous race: {len(added)}")
            entries = entries_by_number(db, race["id"]) if apply else {}

    for code in ("FP1", "FP2", "FP3", "SQ", "S", "Q", "R"):
        session, need = weekend.get(code), wanted.get(code)
        if session is None or need is None:
            continue
        def get(path: str, key=session["session_key"], cache: dict[str, list[dict]] = {}) -> list[dict]:  # noqa: B006
            if (key, path) not in cache:                     # one call per session and endpoint
                cache[(key, path)] = fetch(path, session_key=key)
            return cache[(key, path)]

        messages = get("race_control") if code in RACE_LIKE else None
        if not is_final(session, code, messages, now):
            continue
        sid = session_id_for(db, race["id"], code, session, apply)
        start = ts(session["date_start"])
        filled_laps = False
        if need["laps"]:
            have = entries_with_laps(db, sid)
            missing = {car: e for car, e in entries.items() if e not in have}
            rows = lap_rows(code, get("laps"), get("stints"), get("pit"), get("race_control"), start, missing, sid or 0)
            if apply and sid is not None:
                insert_rows(db, "laps", [{**{LAP_COLUMNS[k]: v for k, v in r.items()}, "position_on_track": r["pos"]}
                                         for r in rows])
            filled_laps = bool(rows)
            if rows:
                done.append(f"{code}: {len(rows)} laps for {len({r['e'] for r in rows})} cars")

        if need["quali"] and sid is not None:
            times = quali_times(get("session_result"))
            stored = {int(e): (q1, q2, q3) for e, q1, q2, q3 in db.execute(text(
                "SELECT race_entry_id, q1_time, q2_time, q3_time FROM qualifying_results WHERE session_id = :s"),
                {"s": sid})}
            filled = 0
            for car, (q1, q2, q3, position) in times.items():
                entry = entries.get(car)
                if entry is None or (q1 is None and q2 is None and q3 is None):
                    continue
                if entry not in stored:
                    if apply:
                        db.execute(text("""INSERT INTO qualifying_results (session_id, race_entry_id, q1_time, q2_time,
                                           q3_time, final_position) VALUES (:s, :e, :q1, :q2, :q3, :p)"""),
                                   {"s": sid, "e": entry, "q1": q1, "q2": q2, "q3": q3, "p": position})
                    filled += 1
                elif all(v is None for v in stored[entry]):
                    if apply:
                        db.execute(text("""UPDATE qualifying_results SET q1_time = :q1, q2_time = :q2, q3_time = :q3
                                           WHERE session_id = :s AND race_entry_id = :e"""),
                                   {"s": sid, "e": entry, "q1": q1, "q2": q2, "q3": q3})
                    filled += 1
            if filled:
                done.append(f"Q: times for {filled} drivers")

        if need["weather"] and sid is not None:
            summary = weather_summary(get("weather"))
            if summary:
                onset = rain_onset_lap(get("weather"), get("laps")) if code == "R" and summary["rain"] else None
                if apply:
                    db.execute(text("""INSERT INTO session_weather (session_id, air_temp_avg, track_temp_avg, humidity_avg,
                                       rainfall, wind_speed_avg, rain_onset_lap)
                                       VALUES (:s, :a, :t, :h, :r, :w, :o) ON CONFLICT (session_id) DO NOTHING"""),
                               {"s": sid, "a": summary["air"], "t": summary["track"], "h": summary["humidity"],
                                "r": summary["rain"], "w": summary["wind"], "o": onset})
                done.append(f"{code}: weather ({'wet' if summary['rain'] else 'dry'}"
                            + (f", rain from lap {onset})" if onset else ")"))

        # race-level data only together with the race's laps, so a race FastF1 loaded keeps its own
        if code != "R" or sid is None or not filled_laps:
            continue
        laps = get("laps")
        leader_starts: dict[int, float] = {}
        for l in laps:
            if (s := ts(l.get("date_start"))) is not None:
                leader_starts[int(l["lap_number"])] = min(s, leader_starts.get(int(l["lap_number"]), s))
        samples = status_samples(get("race_control"), start, leader_starts)
        if race["safety_car_periods"] is None:
            sc, vsc, red = neutralisation_counts(samples)
            if apply:
                db.execute(text("""UPDATE races SET safety_car_periods = :sc, vsc_periods = :vsc, red_flags = :rf
                                   WHERE id = :r AND safety_car_periods IS NULL"""),
                           {"sc": sc, "vsc": vsc, "rf": red, "r": race["id"]})
            done.append(f"R: Safety Car {sc}, VSC {vsc}, red flags {red}")
        if not db.execute(text("SELECT 1 FROM session_track_status_intervals WHERE session_id = :s LIMIT 1"),
                          {"s": sid}).first():
            intervals = status_intervals(samples, start)
            if apply:
                insert_rows(db, "session_track_status_intervals",
                            [{"session_id": sid, "start_time_seconds": i["start"], "end_time_seconds": i["end"],
                              "status_code": i["status_code"], "status_name": i["status_name"], "source": "openf1"}
                             for i in intervals])
            done.append(f"R: {len(intervals)} track status intervals")
        if not db.execute(text("SELECT 1 FROM race_strategy_pit_stops WHERE race_id = :r LIMIT 1"),
                          {"r": race["id"]}).first():
            raw = [ReconstructedPitStop(driver=str(v["car"]), pit_lap=v["lap"], pit_in_time_seconds=round(v["pit_in"] - start, 3),
                                        pit_out_time_seconds=round(v["pit_out"] - start, 3),
                                        total_pit_lane_seconds=round(v["lane"], 3), driver_number=v["car"])
                   for v in pit_visits(get("pit"))]
            stops, removed = filter_pit_stop_outliers(raw, config=PitIngestionConfig())
            stops = [s for s in stops if s.driver_number in entries]
            if apply:
                insert_rows(db, "race_strategy_pit_stops",
                            [{"race_id": race["id"], "race_entry_id": entries[s.driver_number], "pit_lap": s.pit_lap,
                              "pit_in_time_seconds": s.pit_in_time_seconds, "pit_out_time_seconds": s.pit_out_time_seconds,
                              "total_pit_lane_seconds": s.total_pit_lane_seconds, "source": "openf1"} for s in stops])
            done.append(f"R: {len(stops)} pit stops ({removed} outliers left out)")
    return done


def main() -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--season", type=int, default=date.today().year)
    parser.add_argument("--apply", action="store_true", help="write (default: dry run)")
    args = parser.parse_args()
    if args.season < 2023:
        print("OpenF1 starts in 2023")
        return 0

    from fetch_starting_grid_v1 import _get, season_sessions

    engine = create_engine(os.environ["DATABASE_URL"])
    sessions = season_sessions(args.season)
    now = datetime.now(timezone.utc).timestamp()
    with engine.connect() as db:
        races = season_races(db, args.season)
        stored = needs(db, args.season)                      # one query for the whole season
    print(f"OpenF1 fill {args.season} ({'apply' if args.apply else 'dry run'}): {len(races)} weekends")
    failures = 0
    for race in races:
        try:
            with engine.begin() as db:                       # one transaction per weekend
                done = fill_race(db, race, args.season, _get, sessions, now, args.apply, stored)
        except Exception as exc:                             # one weekend never stops the rest
            failures += 1
            print(f"  R{race['round_number']:<2} {race['track']:<22} FAILED {type(exc).__name__}: {exc}")
            continue
        if done:
            print(f"  R{race['round_number']:<2} {race['track']:<22} " + "; ".join(done))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
