"""Four simple health checks: freshness, live error, interval coverage and drift."""

import logging
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import psycopg

from . import db
from .config import get_settings

log = logging.getLogger(__name__)
WINDOW_DAYS = 28


def psi(reference: pd.Series, current: pd.Series, bins: int = 5) -> float:
    """Population Stability Index: how far two distributions are apart. Above 0.25 is large."""
    edges = np.unique(np.quantile(reference, np.linspace(0, 1, bins + 1)[1:-1]))
    size = len(edges) + 1
    a = np.bincount(np.searchsorted(edges, reference), minlength=size) / len(reference)
    b = np.bincount(np.searchsorted(edges, current), minlength=size) / len(current)
    a, b = np.clip(a, 1e-3, None), np.clip(b, 1e-3, None)
    return float(((b - a) * np.log(b / a)).sum())


def _drift(series: pd.Series, today: date) -> float | None:
    """Compare the last 28 days with the same 28 days a year earlier.

    Comparing with the whole training set would raise an alarm every winter.
    364 days keeps the weekdays aligned.
    """
    end = pd.Timestamp(today, tz="UTC")
    span, year = pd.Timedelta(days=WINDOW_DAYS), pd.Timedelta(days=364)
    current = series[(series.index >= end - span) & (series.index < end)]
    reference = series[(series.index >= end - year - span) & (series.index < end - year)]
    if min(len(current), len(reference)) < 24 * 14:
        return None
    return psi(reference, current)


def run_checks(conn: psycopg.Connection, now: datetime | None = None) -> pd.DataFrame:
    now = now or datetime.now(UTC)
    today = now.date()
    source = get_settings().demand_source
    since = today - timedelta(days=364 + WINDOW_DAYS + 2)
    demand = db.load_demand(conn, source, since)
    weather = db.load_weather(conn, since)

    recent = db.query(
        conn,
        """SELECT avg(abs_error_mw) FILTER (WHERE role = 'model')             AS live_mae,
                  avg(abs_error_mw) FILTER (WHERE model_name = 'naive_weekly') AS naive_mae,
                  avg(inside_80::int)::float8                                  AS coverage
           FROM v_forecast_scored
           WHERE demand_source = %s AND target_date >= %s""",
        (source, today - timedelta(days=WINDOW_DAYS)),
    ).iloc[0]
    live, naive = recent["live_mae"], recent["naive_mae"]
    age = (now - demand.index.max()).total_seconds() / 3600 if len(demand) else None

    # name, value, threshold, is it a problem?
    checks = [
        ("demand_age_hours", age, 6.0, lambda v: v > 6),
        ("mae_vs_naive_weekly", live / naive if live and naive else None, 1.0, lambda v: v > 1),
        ("coverage_80", recent["coverage"], 0.70, lambda v: v < 0.70),
        ("drift_demand", _drift(demand, today), 0.25, lambda v: v > 0.25),
        (
            "drift_temperature",
            _drift(weather["temperature_c"], today),
            0.25,
            lambda v: v > 0.25,
        ),
    ]
    rows = []
    for name, value, threshold, is_problem in checks:
        missing = value is None or pd.isna(value)
        status = "no data" if missing else "warning" if is_problem(value) else "ok"
        rows.append((now, name, None if missing else float(value), threshold, status))
        if status == "warning":
            log.warning("Check %s: %.3f (threshold %.2f)", name, value, threshold)
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO monitoring_check (checked_at, check_name, value, threshold, status)
               VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
            rows,
        )
    conn.commit()
    return pd.DataFrame(rows, columns=["checked_at", "check_name", "value", "threshold", "status"])
