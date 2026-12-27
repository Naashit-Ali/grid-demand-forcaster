"""Time rules. Storage is always UTC; people and calendars use Europe/Budapest.

A local day has 23 hours in spring when clocks go forward and 25 in autumn when they go back.
Every other module asks this one for target hours, so that logic lives in a single place.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from .config import ISSUE_HOUR, TIMEZONE

TZ = ZoneInfo(TIMEZONE)


def local_midnight_utc(day: date) -> pd.Timestamp:
    return pd.Timestamp(datetime.combine(day, time(0), tzinfo=TZ)).tz_convert("UTC")


def target_hours(day: date) -> pd.DatetimeIndex:
    """UTC start times of every hour in a local day: 23, 24 or 25 of them."""
    return pd.date_range(
        local_midnight_utc(day),
        local_midnight_utc(day + timedelta(days=1)),
        freq="h",
        inclusive="left",
    )


def issue_time(target_day: date) -> pd.Timestamp:
    """The 09:00 local cutoff on the day before the target day, in UTC."""
    issued = datetime.combine(target_day - timedelta(days=1), time(ISSUE_HOUR), tzinfo=TZ)
    return pd.Timestamp(issued).tz_convert("UTC")


def next_target_day(now: datetime) -> date:
    """Tomorrow, once 09:00 local has passed. Before that there is nothing to issue yet."""
    local = now.astimezone(TZ)
    if local.hour < ISSUE_HOUR:
        raise ValueError(f"It is {local:%H:%M} in Budapest. Forecasts are issued from 09:00.")
    return local.date() + timedelta(days=1)


def local_dates(index: pd.DatetimeIndex) -> np.ndarray:
    return index.tz_convert(TIMEZONE).date


def shift_local_days(index: pd.DatetimeIndex, days: int) -> pd.DatetimeIndex:
    """The same wall-clock hour some days earlier, in UTC.

    18:00 today should be compared with 18:00 last week even if the clocks changed between.
    A skipped hour moves forward to the next real hour; a repeated hour uses its first pass.
    """
    naive = index.tz_convert(TIMEZONE).tz_localize(None) - pd.Timedelta(days=days)
    local = naive.tz_localize(
        TIMEZONE, nonexistent="shift_forward", ambiguous=np.ones(len(naive), dtype=bool)
    )
    return local.tz_convert("UTC")
