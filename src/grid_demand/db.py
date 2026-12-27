"""PostgreSQL access. Writes are upserts, so any job can be run twice without harm."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from importlib.resources import files

import pandas as pd
import psycopg
from psycopg.rows import dict_row

from .config import LOCATIONS, get_settings

WEATHER_COLUMNS = ["temperature_c", "solar_radiation_wm2", "wind_speed_kmh", "cloud_cover_pct"]


def connect() -> psycopg.Connection:
    conn = psycopg.connect(get_settings().database_url, row_factory=dict_row)
    conn.execute("SET TIME ZONE 'UTC'")  # otherwise results follow the server's local zone
    conn.commit()
    return conn


def migrate(conn: psycopg.Connection) -> None:
    folder = files("grid_demand") / "sql"
    for script in sorted(folder.iterdir(), key=lambda p: p.name):
        if script.name.endswith(".sql"):
            conn.execute(script.read_text())
    conn.commit()


def query(conn: psycopg.Connection, sql: str, params: tuple | dict = ()) -> pd.DataFrame:
    cur = conn.execute(sql, params)
    columns = [c.name for c in cur.description]
    return pd.DataFrame(cur.fetchall(), columns=columns)


def upsert_demand(conn: psycopg.Connection, source: str, df: pd.DataFrame) -> int:
    """df columns: ts_utc, interval_minutes, demand_mw. first_seen_at is kept on updates."""
    rows = [
        (source, r.ts_utc.to_pydatetime(), int(r.interval_minutes), float(r.demand_mw))
        for r in df.itertuples()
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO demand_observation (source, ts_utc, interval_minutes, demand_mw)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (source, ts_utc) DO UPDATE
            SET demand_mw = EXCLUDED.demand_mw,
                interval_minutes = EXCLUDED.interval_minutes,
                updated_at = now()
            WHERE demand_observation.demand_mw IS DISTINCT FROM EXCLUDED.demand_mw
               OR demand_observation.interval_minutes <> EXCLUDED.interval_minutes
            """,
            rows,
        )
    conn.commit()
    return len(rows)


def upsert_weather(conn: psycopg.Connection, df: pd.DataFrame) -> int:
    rows = [
        (r.location, r.valid_time_utc.to_pydatetime(), *(getattr(r, c) for c in WEATHER_COLUMNS))
        for r in df.itertuples()
    ]
    with conn.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO weather_forecast (location, valid_time_utc, temperature_c,
                                          solar_radiation_wm2, wind_speed_kmh, cloud_cover_pct)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (location, valid_time_utc) DO UPDATE
            SET temperature_c = EXCLUDED.temperature_c,
                solar_radiation_wm2 = EXCLUDED.solar_radiation_wm2,
                wind_speed_kmh = EXCLUDED.wind_speed_kmh,
                cloud_cover_pct = EXCLUDED.cloud_cover_pct,
                ingested_at = now()
            """,
            rows,
        )
    conn.commit()
    return len(rows)


def load_demand(conn: psycopg.Connection, source: str, since: date | None = None) -> pd.Series:
    """Hourly demand in MW, indexed by UTC hour start."""
    df = query(
        conn,
        """SELECT ts_utc, demand_mw FROM v_demand_hourly
           WHERE source = %s AND ts_utc >= coalesce(%s::date, '2000-01-01') ORDER BY ts_utc""",
        (source, since),
    )
    index = pd.DatetimeIndex(pd.to_datetime(df["ts_utc"], utc=True), name="ts_utc")
    return pd.Series(df["demand_mw"].to_numpy(dtype=float), index=index, name="demand_mw")


def load_weather(conn: psycopg.Connection, since: date | None = None) -> pd.DataFrame:
    """Population-weighted national weather. Hours missing any city are left out."""
    df = query(
        conn,
        """SELECT * FROM weather_forecast
           WHERE valid_time_utc >= coalesce(%s::date, '2000-01-01')""",
        (since,),
    )
    if df.empty:
        return pd.DataFrame(columns=WEATHER_COLUMNS, index=pd.DatetimeIndex([], tz="UTC"))
    df["valid_time_utc"] = pd.to_datetime(df["valid_time_utc"], utc=True)
    total = sum(weight for *_, weight in LOCATIONS.values())
    result = {}
    for column in WEATHER_COLUMNS:
        wide = df.pivot(index="valid_time_utc", columns="location", values=column).astype(float)
        wide = wide.reindex(columns=list(LOCATIONS))
        weights = pd.Series({name: w / total for name, (_, _, w) in LOCATIONS.items()})
        result[column] = wide.mul(weights).sum(axis=1, skipna=False)
    return pd.DataFrame(result).dropna(subset=["temperature_c"]).sort_index()


def insert_forecasts(conn: psycopg.Connection, df: pd.DataFrame) -> int:
    """Existing rows win. A rerun must never rewrite a forecast that was already issued."""
    columns = [
        "target_ts_utc", "model_name", "issue_time_utc", "role", "mode", "model_version",
        "demand_source", "yhat_mw", "lower_80_mw", "upper_80_mw",
    ]  # fmt: skip
    clean = df[columns].astype(object).where(df[columns].notna(), None)
    inserted = 0
    with conn.cursor() as cur:
        cur.executemany(
            f"""INSERT INTO forecast ({", ".join(columns)})
                VALUES ({", ".join(["%s"] * len(columns))})
                ON CONFLICT (target_ts_utc, model_name) DO NOTHING""",
            list(clean.itertuples(index=False, name=None)),
        )
        inserted = cur.rowcount
    conn.commit()
    return inserted


def log_issues(conn: psycopg.Connection, issues: list[tuple[str, pd.Timestamp, str]]) -> None:
    with conn.cursor() as cur:
        cur.executemany(
            """INSERT INTO data_quality_issue (check_name, ts_utc, details) VALUES (%s, %s, %s)
               ON CONFLICT (check_name, ts_utc)
               DO UPDATE SET details = EXCLUDED.details, found_at = now()""",
            [(name, ts.to_pydatetime(), details) for name, ts, details in issues],
        )
    conn.commit()


@contextmanager
def track_run(conn: psycopg.Connection, job_name: str) -> Iterator[None]:
    """Record start, end and outcome of a job, including failures."""
    row = conn.execute(
        "INSERT INTO pipeline_run (job_name) VALUES (%s) RETURNING id", (job_name,)
    ).fetchone()
    conn.commit()
    finish = "UPDATE pipeline_run SET finished_at = now(), status = %s, message = %s WHERE id = %s"
    try:
        yield
    except Exception as error:
        conn.rollback()
        # Only the error type: messages from HTTP clients can contain URLs with tokens.
        conn.execute(finish, ("failed", type(error).__name__, row["id"]))
        conn.commit()
        raise
    conn.execute(finish, ("success", None, row["id"]))
    conn.commit()
