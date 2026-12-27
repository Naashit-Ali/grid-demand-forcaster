"""Read-only API over stored forecasts. It never loads a model, so it starts fast."""

from collections.abc import Iterator
from datetime import date, datetime
from typing import Annotated, Literal

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Response
from pydantic import BaseModel

from . import db
from .config import get_settings

app = FastAPI(
    title="Hungary electricity demand forecast",
    description="Day-ahead hourly forecasts, issued with data known at 09:00 Budapest time.",
)


def get_conn() -> Iterator[psycopg.Connection]:
    try:
        conn = db.connect()
    except psycopg.OperationalError:
        raise HTTPException(503, "Database unavailable") from None
    with conn:
        yield conn


Conn = Annotated[psycopg.Connection, Depends(get_conn)]


class Health(BaseModel):
    status: Literal["ok", "stale"]
    newest_demand_utc: datetime | None
    newest_forecast_utc: datetime | None


class ForecastHour(BaseModel):
    target_ts_utc: datetime
    yhat_mw: float
    lower_80_mw: float
    upper_80_mw: float


class Forecast(BaseModel):
    target_date: date
    issue_time_utc: datetime
    created_at: datetime
    model_version: str
    mode: Literal["live", "replay"]
    demand_source: str
    hours: list[ForecastHour]


class ModelError(BaseModel):
    model_name: str
    hours_scored: int
    mae_mw: float
    rmse_mw: float
    coverage_80: float | None


class Metrics(BaseModel):
    days: int
    models: list[ModelError]


class ModelInfo(BaseModel):
    version: str
    recipe: str
    trained_until: date
    promoted_at: datetime


@app.get("/health")
def health(conn: Conn, response: Response) -> Health:
    """'stale' (HTTP 503) means there is no forecast for any future hour."""
    source = get_settings().demand_source
    row = conn.execute(
        """SELECT (SELECT max(ts_utc) FROM demand_observation WHERE source = %(s)s) AS demand,
                  (SELECT max(target_ts_utc) FROM forecast WHERE demand_source = %(s)s) AS forecast,
                  (SELECT max(target_ts_utc) > now() FROM forecast
                   WHERE demand_source = %(s)s) AS is_fresh""",
        {"s": source},
    ).fetchone()
    if not row["is_fresh"]:
        response.status_code = 503
    return Health(
        status="ok" if row["is_fresh"] else "stale",
        newest_demand_utc=row["demand"],
        newest_forecast_utc=row["forecast"],
    )


@app.get("/forecast")
def forecast(conn: Conn, day: Annotated[date | None, Query()] = None) -> Forecast:
    """The forecast for one local day. Without `day`, the newest one."""
    rows = conn.execute(
        """WITH f AS (
               SELECT *, (target_ts_utc AT TIME ZONE 'Europe/Budapest')::date AS target_date
               FROM forecast WHERE role = 'model' AND demand_source = %(s)s)
           SELECT * FROM f
           WHERE target_date = coalesce(%(day)s::date, (SELECT max(target_date) FROM f))
           ORDER BY target_ts_utc""",
        {"s": get_settings().demand_source, "day": day},
    ).fetchall()
    if not rows:
        raise HTTPException(404, "No forecast for that day")
    return Forecast(**rows[0], hours=[ForecastHour(**r) for r in rows])


@app.get("/metrics")
def metrics(conn: Conn, days: Annotated[int, Query(ge=1, le=365)] = 28) -> Metrics:
    """Measured error of issued forecasts over recent days, next to the baselines."""
    rows = conn.execute(
        """SELECT model_name, count(*) AS hours_scored, avg(abs_error_mw) AS mae_mw,
                  sqrt(avg(power(yhat_mw - actual_mw, 2))) AS rmse_mw,
                  avg(inside_80::int)::float8 AS coverage_80
           FROM v_forecast_scored
           WHERE demand_source = %s AND target_date > current_date - %s::int
           GROUP BY model_name ORDER BY mae_mw""",
        (get_settings().demand_source, days),
    ).fetchall()
    return Metrics(days=days, models=[ModelError(**r) for r in rows])


@app.get("/model-info")
def model_info(conn: Conn) -> ModelInfo:
    row = conn.execute(
        """SELECT version, recipe, trained_until, promoted_at FROM model_version
           WHERE promoted_at IS NOT NULL AND retired_at IS NULL
           ORDER BY promoted_at DESC LIMIT 1"""
    ).fetchone()
    if row is None:
        raise HTTPException(404, "No live model yet")
    return ModelInfo(**row)
