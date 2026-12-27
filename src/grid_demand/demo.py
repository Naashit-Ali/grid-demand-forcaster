"""Synthetic data for tests and the demo. These numbers are invented, not Hungarian demand."""

from datetime import date

import numpy as np
import pandas as pd

from .calendar_hu import calendar_features
from .config import LOCATIONS, TIMEZONE
from .timeutils import local_midnight_utc


def synthetic_weather(start: date, end: date, seed: int = 1) -> pd.DataFrame:
    """Hourly weather per city, from start up to (not including) end."""
    rng = np.random.default_rng(seed)
    index = pd.date_range(
        local_midnight_utc(start), local_midnight_utc(end), freq="h", inclusive="left"
    )
    local = index.tz_convert(TIMEZONE)
    season = -np.cos(2 * np.pi * (local.day_of_year - 15) / 365.25)
    slow = pd.Series(rng.normal(0, 1, len(index))).ewm(halflife=48).mean().to_numpy() * 25
    daylight = np.clip(np.sin(np.pi * (local.hour - 6) / 13), 0, None)
    frames = []
    for i, name in enumerate(LOCATIONS):
        cloud = np.clip(50 + slow * 3 + rng.normal(0, 15, len(index)), 0, 100)
        warm_hours = np.cos(2 * np.pi * (local.hour - 15) / 24)
        frames.append(
            pd.DataFrame(
                {
                    "location": name,
                    "valid_time_utc": index,
                    "temperature_c": 11.5 + 11 * season + 4 * warm_hours + slow - 0.3 * i,
                    "solar_radiation_wm2": daylight * (450 + 300 * season) * (1 - cloud / 160),
                    "wind_speed_kmh": np.abs(rng.normal(11, 5, len(index))),
                    "cloud_cover_pct": cloud,
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def synthetic_demand(weather: pd.DataFrame, seed: int = 2) -> pd.DataFrame:
    """Hourly demand with daily, weekly, holiday and temperature effects plus noise."""
    rng = np.random.default_rng(seed)
    mean = weather.groupby("valid_time_utc")[["temperature_c", "solar_radiation_wm2"]].mean()
    index = mean.index
    local = index.tz_convert(TIMEZONE)
    day_off = calendar_features(local.date)["is_day_off"].reindex(local.date).to_numpy()
    shape = -np.cos(2 * np.pi * (local.hour - 3) / 24) + 0.35 * np.exp(
        -((local.hour - 19) ** 2) / 6
    )
    noise = pd.Series(rng.normal(0, 1, len(index))).ewm(halflife=12).mean().to_numpy() * 160
    demand = (
        4700
        + 650 * shape
        - 550 * day_off
        + 28 * np.clip(16 - mean["temperature_c"], 0, None)
        + 45 * np.clip(mean["temperature_c"] - 22, 0, None)
        - 0.7 * mean["solar_radiation_wm2"]
        + noise
        + rng.normal(0, 35, len(index))
    )
    return pd.DataFrame({"ts_utc": index, "interval_minutes": 60, "demand_mw": demand.to_numpy()})
