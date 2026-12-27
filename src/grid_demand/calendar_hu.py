"""Hungarian public holidays, bridge days and working Saturdays."""

from collections.abc import Iterable
from datetime import date, timedelta

import holidays
import pandas as pd


def calendar_features(days: Iterable[date]) -> pd.DataFrame:
    """One row per day. The holidays package includes Hungary's moved working days."""
    days = sorted(set(days))
    years = range(days[0].year - 1, days[-1].year + 2)
    hu = holidays.Hungary(years=years)

    def is_off(day: date) -> bool:
        return not hu.is_working_day(day)

    one = timedelta(days=1)
    return pd.DataFrame(
        {
            "is_holiday": [d in hu for d in days],
            "is_working_saturday": [d.weekday() == 5 and hu.is_working_day(d) for d in days],
            "is_day_off": [is_off(d) for d in days],
            "day_off_before": [is_off(d - one) for d in days],
            "day_off_after": [is_off(d + one) for d in days],
        },
        index=pd.Index(days, name="day"),
    ).astype(int)
