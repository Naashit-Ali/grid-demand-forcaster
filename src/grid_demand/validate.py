"""Data quality checks. Bad values are dropped and every problem is written down."""

import pandas as pd

from .config import MAX_DEMAND_MW, MAX_SPIKE_MW, MIN_DEMAND_MW

Issue = tuple[str, pd.Timestamp, str]


def clean_demand(df: pd.DataFrame) -> tuple[pd.DataFrame, list[Issue]]:
    """Remove duplicates and impossible values from raw observations."""
    issues: list[Issue] = []

    duplicated = df.duplicated("ts_utc", keep="last")
    issues += [("duplicate", ts, "Kept the last value") for ts in df.loc[duplicated, "ts_utc"]]
    df = df[~duplicated]

    # A single reading far from its neighbours is a meter or transmission error. In Hungary's
    # 2024-2026 data ordinary 15-minute values stay within 450 MW of the local median.
    if (df["interval_minutes"] == 15).all():
        df = df.sort_values("ts_utc")
        middle = df["demand_mw"].rolling(9, center=True, min_periods=5).median()
        spike = (df["demand_mw"] - middle).abs() > MAX_SPIKE_MW
        issues += [
            ("spike", r.ts_utc, f"{r.demand_mw:.0f} MW dropped") for r in df[spike].itertuples()
        ]
        df = df[~spike]

    bad = ~df["demand_mw"].between(MIN_DEMAND_MW, MAX_DEMAND_MW)
    issues += [
        ("unrealistic_value", r.ts_utc, f"{r.demand_mw:.0f} MW dropped")
        for r in df[bad].itertuples()
    ]
    return df[~bad].sort_values("ts_utc").reset_index(drop=True), issues


def find_gaps(demand: pd.Series) -> list[Issue]:
    """Report each run of missing hours between the first and last observation."""
    if demand.empty:
        return []
    expected = pd.date_range(demand.index[0], demand.index[-1], freq="h")
    missing = expected.difference(demand.index)
    if missing.empty:
        return []
    group = (missing.to_series().diff() != pd.Timedelta(hours=1)).cumsum()
    return [
        ("missing_hours", hours.index[0], f"{len(hours)} hour(s) missing")
        for _, hours in missing.to_series().groupby(group)
    ]


def find_late_data(demand: pd.Series, cutoff: pd.Timestamp, delay_hours: int) -> list[Issue]:
    """Warn when the newest value that should be public at the cutoff is not there yet."""
    expected = cutoff - pd.Timedelta(hours=1 + delay_hours)
    newest = demand.index.max() if len(demand) else None
    if newest is not None and newest >= expected:
        return []
    return [("late_data", expected, f"Newest demand hour is {newest}")]
