"""Archived weather forecasts from Open-Meteo (CC BY 4.0, non-commercial free tier).

We use the `_previous_day2` values: what was predicted 48 hours before each hour. For any hour
of tomorrow that prediction was made yesterday, so it always existed at 09:00 today.
`_previous_day1` would look better in a backtest, but for tomorrow afternoon it is only made
this afternoon, after our cutoff. Using it would leak the future.

Docs: https://open-meteo.com/en/docs/previous-runs-api
"""

from collections.abc import Iterator
from datetime import date, timedelta

import pandas as pd

from ..config import LOCATIONS
from . import SourceError, get

URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
CHUNK_DAYS = 90
SUFFIX = "_previous_day2"
VARIABLES = {
    "temperature_2m": "temperature_c",
    "shortwave_radiation": "solar_radiation_wm2",
    "wind_speed_10m": "wind_speed_kmh",
    "cloud_cover": "cloud_cover_pct",
}


def parse(payload: list[dict]) -> pd.DataFrame:
    if len(payload) != len(LOCATIONS):
        raise SourceError(f"Expected {len(LOCATIONS)} locations, got {len(payload)}")
    frames = []
    for name, block in zip(LOCATIONS, payload, strict=True):
        hourly = block["hourly"]
        frame = pd.DataFrame({new: hourly[old + SUFFIX] for old, new in VARIABLES.items()})
        frame.insert(0, "valid_time_utc", pd.to_datetime(hourly["time"], utc=True))
        frame.insert(0, "location", name)
        frames.append(frame)
    return pd.concat(frames, ignore_index=True).dropna().reset_index(drop=True)


def fetch(start: date, end: date) -> Iterator[pd.DataFrame]:
    """Yield weather in chunks. Dates are UTC days, both included."""
    while start <= end:
        stop = min(start + timedelta(days=CHUNK_DAYS - 1), end)
        response = get(
            URL,
            {
                "latitude": ",".join(str(lat) for lat, _, _ in LOCATIONS.values()),
                "longitude": ",".join(str(lon) for _, lon, _ in LOCATIONS.values()),
                "hourly": ",".join(v + SUFFIX for v in VARIABLES),
                "start_date": str(start),
                "end_date": str(stop),
            },
        )
        yield parse(response.json())
        start = stop + timedelta(days=1)
