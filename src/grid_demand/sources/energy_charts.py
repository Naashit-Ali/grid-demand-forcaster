"""Hungarian demand from Energy-Charts (CC BY 4.0, credit energy-charts.info).

Docs: https://api.energy-charts.info/llms.txt
"""

import time
from collections.abc import Iterator
from datetime import date, timedelta

import pandas as pd

from . import SourceError, get

URL = "https://api.energy-charts.info/v2/public_power"
CHUNK_DAYS = 90
PAUSE_SECONDS = 31  # the public limit is about 2 requests per minute


def parse(payload: dict) -> pd.DataFrame:
    """Turn the v2 JSON envelope into ts_utc, interval_minutes, demand_mw.

    The docs do not list series ids, so we look for the series called exactly "Load"
    and stop with the available names if it is missing. We never guess.
    """
    names = {s["id"]: s.get("name", "") for s in payload.get("series", [])}
    matches = [i for i, n in names.items() if "load" in (i.strip().lower(), n.strip().lower())]
    if len(matches) != 1:
        raise SourceError(f"Expected one 'Load' series, got {matches}. Available: {names}")
    unit = payload.get("unit", "MW")
    if unit != "MW":
        raise SourceError(f"Expected MW, got {unit}")
    records = [(r["timestamp"], r["values"].get(matches[0])) for r in payload["data"]]
    df = pd.DataFrame(records, columns=["ts_utc", "demand_mw"])
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    df["demand_mw"] = pd.to_numeric(df["demand_mw"])
    df["interval_minutes"] = int(payload["interval_minutes"])
    return df.dropna(subset=["demand_mw"]).reset_index(drop=True)


def fetch(start: date, end: date) -> Iterator[pd.DataFrame]:
    """Yield demand in chunks, both dates included."""
    while start <= end:
        stop = min(start + timedelta(days=CHUNK_DAYS - 1), end)
        response = get(URL, {"country": "hu", "start": str(start), "end": str(stop)})
        yield parse(response.json())
        start = stop + timedelta(days=1)
        if start <= end:
            time.sleep(PAUSE_SECONDS)
