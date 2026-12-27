"""Hungarian demand straight from MAVIR, the national grid operator. No key needed.

This is the Excel export behind the public chart "Rendszerterhelés Terv és Tény adatok".
The column we use is the same quantity ENTSO-E publishes as actual total load.
MAVIR's terms for republishing the data were not found, so credit MAVIR and check with them
before using it commercially.
"""

import io
import time
import warnings
from collections.abc import Iterator
from datetime import date, timedelta

import pandas as pd

from ..timeutils import local_midnight_utc
from . import SourceError, get

URL = "https://www.mavir.hu/rtdwweb/webuser/chart/7678/export"
LOAD_COLUMN = "Nettó rendszerterhelés tény - üzemirányítási"
CHUNK_DAYS = 180
PAUSE_SECONDS = 12  # the site refuses quick bursts
STEP = pd.Timedelta(minutes=15)


def parse(content: bytes) -> pd.DataFrame:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # the file has no default cell style
        raw = pd.read_excel(io.BytesIO(content))
    missing = {"Időpont", LOAD_COLUMN} - set(raw.columns)
    if missing:
        raise SourceError(f"MAVIR's file changed. Missing {missing}, found {list(raw.columns)}")
    times = pd.to_datetime(raw["Időpont"], format="%Y.%m.%d %H:%M:%S %z", utc=True)
    df = pd.DataFrame(
        {
            "ts_utc": times.dt.floor("15min"),  # stamps carry stray seconds
            "interval_minutes": 15,
            "demand_mw": pd.to_numeric(raw[LOAD_COLUMN], errors="coerce"),
        }
    )
    return df.dropna().drop_duplicates("ts_utc", keep="last").reset_index(drop=True)


def fetch(start: date, end: date) -> Iterator[pd.DataFrame]:
    """Yield demand in chunks, both local dates included."""
    while start <= end:
        stop = min(start + timedelta(days=CHUNK_DAYS - 1), end)
        first, last = local_midnight_utc(start), local_midnight_utc(stop + timedelta(days=1))
        response = get(
            URL,
            {
                "exportType": "xlsx",
                # The export begins one step after fromTime.
                "fromTime": int((first - STEP).timestamp() * 1000),
                "toTime": int(last.timestamp() * 1000),
                "periodType": "min",
                "period": 15,
            },
        )
        rows = parse(response.content)
        yield rows[(rows["ts_utc"] >= first) & (rows["ts_utc"] < last)]
        start = stop + timedelta(days=1)
        if start <= end:
            time.sleep(PAUSE_SECONDS)
