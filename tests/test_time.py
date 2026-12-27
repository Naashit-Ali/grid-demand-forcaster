"""Time zones and daylight saving. Clocks changed on 29 March and 25 October 2026."""

from datetime import UTC, date, datetime

import pandas as pd
import pytest

from grid_demand.features import build_features
from grid_demand.timeutils import issue_time, next_target_day, shift_local_days, target_hours


@pytest.mark.parametrize(
    ("day", "hours"),
    [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25), (date(2026, 12, 25), 24)],
)
def test_day_length(day, hours):
    index = target_hours(day)
    assert len(index) == hours
    assert index.is_unique
    assert set(index.tz_convert("Europe/Budapest").date) == {day}


def test_issue_time_follows_local_clock():
    assert issue_time(date(2026, 1, 11)) == pd.Timestamp("2026-01-10 08:00", tz="UTC")
    assert issue_time(date(2026, 7, 11)) == pd.Timestamp("2026-07-10 07:00", tz="UTC")


def test_target_day_uses_budapest_date_and_waits_for_nine():
    assert next_target_day(datetime(2026, 7, 10, 7, 0, tzinfo=UTC)) == date(2026, 7, 11)
    with pytest.raises(ValueError, match="09:00"):
        next_target_day(datetime(2026, 7, 10, 6, 59, tzinfo=UTC))


def test_lag_keeps_wall_clock_hour_across_clock_change():
    monday_evening = pd.DatetimeIndex(["2026-03-30 16:00"], tz="UTC")  # 18:00 summer time
    week_earlier = shift_local_days(monday_evening, 7)
    assert week_earlier[0] == pd.Timestamp("2026-03-23 17:00", tz="UTC")  # 18:00 winter time


def test_lag_into_skipped_and_repeated_hours():
    skipped = shift_local_days(pd.DatetimeIndex(["2026-03-30 00:30"], tz="UTC"), 1)
    assert skipped[0] == pd.Timestamp("2026-03-29 01:00", tz="UTC")  # 02:30 did not exist
    repeated = shift_local_days(pd.DatetimeIndex(["2026-10-26 01:00"], tz="UTC"), 1)
    assert repeated[0] == pd.Timestamp("2026-10-25 00:00", tz="UTC")  # first 02:00


@pytest.mark.parametrize("day", [date(2026, 3, 29), date(2026, 10, 25), date(2026, 10, 26)])
def test_features_are_complete_around_clock_changes(demand, weather, day):
    features = build_features(demand, weather, [day])
    assert len(features) == len(target_hours(day))
    assert not features.isna().any().any()
