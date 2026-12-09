"""store_schedule_v1: session start times for the prediction game's pick lock."""

from datetime import date, datetime

import pandas as pd

from store_schedule_v1 import fastf1_times, openf1_times, schedule_rows, utc


def test_utc_from_each_source():
    assert utc(pd.Timestamp("2026-03-07 05:00:00")) == datetime(2026, 3, 7, 5)
    assert utc("2026-03-07T16:00:00+11:00") == datetime(2026, 3, 7, 5)
    assert utc(pd.NaT) is None and utc(None) is None


def test_fastf1_rows_by_round():
    events = [{"RoundNumber": 0, "Session1": "Practice 1", "Session1DateUtc": pd.Timestamp("2026-02-20 07:00")},
              {"RoundNumber": 1, "Session1": "Practice 1", "Session1DateUtc": pd.Timestamp("2026-03-06 01:30"),
               "Session4": "Qualifying", "Session4DateUtc": pd.Timestamp("2026-03-07 05:00"),
               "Session5": "Race", "Session5DateUtc": pd.Timestamp("2026-03-08 04:00"),
               "Session2": "Practice 2", "Session2DateUtc": pd.NaT}]
    assert fastf1_times(events) == {1: {"FP1": datetime(2026, 3, 6, 1, 30), "Q": datetime(2026, 3, 7, 5),
                                        "R": datetime(2026, 3, 8, 4)}}


SESSIONS = [
    {"session_name": "Qualifying", "meeting_key": 7, "date_start": "2026-03-07T16:00:00+11:00"},
    {"session_name": "Race", "meeting_key": 7, "date_start": "2026-03-08T15:00:00+11:00"},
    {"session_name": "Race", "meeting_key": 8, "date_start": "2026-03-15T15:00:00+08:00"},
]


def test_openf1_rows_for_the_nearest_weekend():
    assert openf1_times(SESSIONS, date(2026, 3, 8)) == {"Q": datetime(2026, 3, 7, 5), "R": datetime(2026, 3, 8, 4)}
    assert openf1_times(SESSIONS, date(2026, 6, 1)) == {}


def test_openf1_only_where_fastf1_has_no_qualifying_time():
    races = [{"id": 10, "round_number": 1, "race_date": date(2026, 3, 8)},
             {"id": 11, "round_number": 2, "race_date": date(2026, 3, 15)}]
    asked = []

    def openf1(d):
        asked.append(d)
        return {"Q": datetime(2026, 3, 14, 7)}

    rows = schedule_rows(races, {1: {"Q": datetime(2026, 3, 7, 5)}, 2: {"R": datetime(2026, 3, 15, 7)}}, openf1)
    assert asked == [date(2026, 3, 15)]
    assert rows == [{"r": 10, "t": "Q", "s": datetime(2026, 3, 7, 5), "src": "fastf1"},
                    {"r": 11, "t": "Q", "s": datetime(2026, 3, 14, 7), "src": "openf1"}]
