"""Features for a forecast issued at 09:00 for every hour of the next local day.

The rule for everything here: a demand value may be used only if it was public at the cutoff.
The hour starting at 07:00 ends at 08:00 and is public by 09:00, so it is the newest one we use.
`tests/test_leakage.py` proves the rule by corrupting all later data and comparing results.
"""

from collections.abc import Sequence
from datetime import date

import numpy as np
import pandas as pd

from .calendar_hu import calendar_features
from .config import TIMEZONE, get_settings
from .timeutils import issue_time, shift_local_days, target_hours

LAG_DAYS = (2, 3, 7, 14)

FEATURES = [
    "hour", "day_of_week", "year_sin", "year_cos",
    "is_holiday", "is_working_saturday", "is_day_off", "day_off_before", "day_off_after",
    "lag_recent", "lag_2d", "lag_3d", "lag_7d", "lag_14d", "lag_4w_mean",
    "lag_7d_was_day_off", "lag_2d_was_day_off",
    "level_24h", "level_24h_change", "level_6h_change",
    "temperature_c", "solar_radiation_wm2", "wind_speed_kmh", "cloud_cover_pct",
    "heating_degrees", "cooling_degrees", "temperature_day_mean",
]  # fmt: skip


def build_features(
    demand: pd.Series, weather: pd.DataFrame, target_days: Sequence[date]
) -> pd.DataFrame:
    """One row per target hour, indexed by UTC start time."""
    delay = pd.Timedelta(hours=1 + get_settings().publication_delay_hours)
    hours = [target_hours(d) for d in target_days]
    index = hours[0].append(hours[1:]) if len(hours) > 1 else hours[0]
    sizes = [len(h) for h in hours]
    issued = pd.DatetimeIndex(np.repeat([issue_time(d) for d in target_days], sizes))
    local = index.tz_convert(TIMEZONE)

    out = pd.DataFrame(index=index.rename("target_ts_utc"))
    out["target_day"] = np.repeat(np.array(target_days, dtype=object), sizes)
    out["issue_time_utc"] = issued

    # Calendar: known years ahead.
    out["hour"] = local.hour
    out["day_of_week"] = local.day_of_week
    angle = 2 * np.pi * local.day_of_year / 365.25
    out["year_sin"], out["year_cos"] = np.sin(angle), np.cos(angle)
    week_ago = shift_local_days(index, 7)
    two_days_ago = shift_local_days(index, 2)
    week_ago_day = week_ago.tz_convert(TIMEZONE).date
    two_days_ago_day = two_days_ago.tz_convert(TIMEZONE).date
    calendar = calendar_features([*target_days, *week_ago_day, *two_days_ago_day])
    for column in calendar.columns:
        out[column] = calendar[column].reindex(out["target_day"]).to_numpy()
    out["lag_7d_was_day_off"] = calendar["is_day_off"].reindex(week_ago_day).to_numpy()
    out["lag_2d_was_day_off"] = calendar["is_day_off"].reindex(two_days_ago_day).to_numpy()

    # Past demand at the same wall-clock hour, blanked out if it was not public yet.
    def lag(days: int) -> np.ndarray:
        source = shift_local_days(index, days)
        values = demand.reindex(source).to_numpy(dtype=float)
        return np.where(source + delay <= issued, values, np.nan)

    lags = {d: lag(d) for d in {1, 21, 28, *LAG_DAYS}}
    for days in LAG_DAYS:
        out[f"lag_{days}d"] = lags[days]
    out["lag_recent"] = np.where(np.isnan(lags[1]), lags[2], lags[1])
    out["lag_4w_mean"] = pd.DataFrame({d: lags[d] for d in (7, 14, 21, 28)}).mean(axis=1).to_numpy()

    # Overall level just before the cutoff, and how it moved against a week earlier.
    newest = issued - delay
    week = pd.Timedelta(days=7)
    if demand.empty:
        out[["level_24h", "level_24h_change", "level_6h_change"]] = np.nan
    else:
        full = demand.reindex(pd.date_range(demand.index.min(), demand.index.max(), freq="h"))
        mean_24 = full.rolling(24, min_periods=18).mean()
        mean_6 = full.rolling(6, min_periods=4).mean()
        out["level_24h"] = mean_24.reindex(newest).to_numpy()
        out["level_24h_change"] = out["level_24h"] - mean_24.reindex(newest - week).to_numpy()
        out["level_6h_change"] = (
            mean_6.reindex(newest).to_numpy() - mean_6.reindex(newest - week).to_numpy()
        )

    # Weather predicted 48 hours before each target hour, so before the cutoff.
    known = weather.reindex(index)
    for column in ("temperature_c", "solar_radiation_wm2", "wind_speed_kmh", "cloud_cover_pct"):
        out[column] = known[column].to_numpy(dtype=float)
    out["heating_degrees"] = (16 - out["temperature_c"]).clip(lower=0)
    out["cooling_degrees"] = (out["temperature_c"] - 22).clip(lower=0)
    out["temperature_day_mean"] = out.groupby("target_day")["temperature_c"].transform("mean")
    return out


def add_actuals(features: pd.DataFrame, demand: pd.Series) -> pd.DataFrame:
    """Attach the true demand for training and scoring, dropping hours without it."""
    out = features.copy()
    out["actual_mw"] = demand.reindex(out.index).to_numpy(dtype=float)
    return out.dropna(subset=["actual_mw"])
