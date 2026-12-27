"""Backup source: actual total load (6.1.A) from the ENTSO-E Transparency Platform.

Needs a free token. Actual load is reported not to be on ENTSO-E's free re-use list, so check
the terms before showing these values on a public page.
"""

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from datetime import date, timedelta

import pandas as pd

from ..config import get_settings
from ..timeutils import local_midnight_utc
from . import SourceError, get

URL = "https://web-api.tp.entsoe.eu/api"
HUNGARY = "10YHU-MAVIR----U"
CHUNK_DAYS = 300  # one request may cover at most a year
MINUTES = {"PT15M": 15, "PT30M": 30, "PT60M": 60}


def _strip_namespaces(root: ET.Element) -> ET.Element:
    for element in root.iter():
        element.tag = element.tag.split("}")[-1]
    return root


def parse(xml_text: str) -> pd.DataFrame:
    root = _strip_namespaces(ET.fromstring(xml_text))
    if root.tag == "Acknowledgement_MarketDocument":
        raise SourceError(f"ENTSO-E returned no data: {root.findtext('.//Reason/text')}")
    rows = []
    for period in root.iter("Period"):
        minutes = MINUTES[period.findtext("resolution")]
        step = pd.Timedelta(minutes=minutes)
        start = pd.Timestamp(period.findtext("timeInterval/start")).tz_convert("UTC")
        end = pd.Timestamp(period.findtext("timeInterval/end")).tz_convert("UTC")
        points = {
            int(p.findtext("position")): float(p.findtext("quantity")) for p in period.iter("Point")
        }
        # The compact curve type leaves out points equal to the previous one, so carry forward.
        value = None
        for position in range(1, int((end - start) / step) + 1):
            value = points.get(position, value)
            if value is not None:
                rows.append((start + (position - 1) * step, minutes, value))
    return pd.DataFrame(rows, columns=["ts_utc", "interval_minutes", "demand_mw"])


def fetch(start: date, end: date) -> Iterator[pd.DataFrame]:
    token = get_settings().entsoe_api_token
    if not token:
        raise SourceError("ENTSOE_API_TOKEN is empty. Add it to your .env file.")
    while start <= end:
        stop = min(start + timedelta(days=CHUNK_DAYS - 1), end)
        response = get(
            URL,
            {
                "securityToken": token,
                "documentType": "A65",
                "processType": "A16",
                "outBiddingZone_Domain": HUNGARY,
                "periodStart": f"{local_midnight_utc(start):%Y%m%d%H%M}",
                "periodEnd": f"{local_midnight_utc(stop + timedelta(days=1)):%Y%m%d%H%M}",
            },
        )
        yield parse(response.text)
        start = stop + timedelta(days=1)
