"""The jobs: backfill, train, daily forecast, weekly comparison, rollback."""

import logging
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import psycopg

from . import db, monitoring, registry
from .config import FINAL_TEST_START, HISTORY_START, get_settings
from .evaluation import usable_for_training
from .features import add_actuals, build_features
from .models import BASELINES, predict_baseline, train
from .sources import SourceError, energy_charts, entsoe, mavir, open_meteo
from .timeutils import TZ, issue_time, next_target_day
from .validate import clean_demand, find_gaps, find_late_data

log = logging.getLogger(__name__)
CATCH_UP_DAYS = 14
DEMAND_SOURCES = {"mavir": mavir, "energy_charts": energy_charts, "entsoe": entsoe}


def _today() -> date:
    return datetime.now(TZ).date()


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


# --- Data -----------------------------------------------------------------------------------


def ingest_demand(conn: psycopg.Connection, start: date, end: date) -> None:
    source = get_settings().demand_source
    if source not in DEMAND_SOURCES:
        return  # synthetic and snapshot data are written by their own commands
    for chunk in DEMAND_SOURCES[source].fetch(start, end):
        clean, issues = clean_demand(chunk)
        count = db.upsert_demand(conn, source, clean)
        db.log_issues(conn, issues)
        if count:
            log.info("Demand: %s rows up to %s", count, clean["ts_utc"].max())


def import_snapshot(conn: psycopg.Connection, path: str) -> int:
    """Load demand from a CSV with columns ts_utc, interval_minutes, demand_mw."""
    if get_settings().demand_source != "snapshot":
        raise ValueError("Set DEMAND_SOURCE=snapshot, so files never mix with downloads.")
    raw = pd.read_csv(path)
    raw["ts_utc"] = pd.to_datetime(raw["ts_utc"], utc=True)
    clean, issues = clean_demand(raw)
    db.log_issues(conn, issues)
    count = db.upsert_demand(conn, "snapshot", clean)
    db.log_issues(conn, find_gaps(db.load_demand(conn, "snapshot")))
    return count


def _weather(conn: psycopg.Connection, since: date | None = None) -> pd.DataFrame:
    """Stored weather, or an empty table when the project runs without it."""
    weather = db.load_weather(conn, since)
    return weather if get_settings().use_weather else weather.iloc[:0]


def ingest_weather(conn: psycopg.Connection, start: date, end: date) -> None:
    if get_settings().demand_source == "synthetic" or not get_settings().use_weather:
        return
    for chunk in open_meteo.fetch(start, end):
        count = db.upsert_weather(conn, chunk)
        log.info("Weather: %s rows up to %s", count, chunk["valid_time_utc"].max())


def backfill(conn: psycopg.Connection, start: date = HISTORY_START) -> None:
    """Load all history. Safe to stop and start again."""
    with db.track_run(conn, "backfill"):
        ingest_weather(conn, start, _today() + timedelta(days=1))
        ingest_demand(conn, start, _today())
        db.log_issues(conn, find_gaps(db.load_demand(conn, get_settings().demand_source)))


def load_dataset(conn: psycopg.Connection, start: date, end: date) -> pd.DataFrame:
    """Features and actual demand for a range of target days."""
    demand = db.load_demand(conn, get_settings().demand_source)
    if demand.empty:
        raise SourceError("The database has no demand data. Run the backfill first.")
    data = add_actuals(build_features(demand, _weather(conn), _days(start, end)), demand)
    # Rows without weather or last week's demand teach the model little and hide data problems.
    needed = ["temperature_c", "lag_7d"] if get_settings().use_weather else ["lag_7d"]
    data = data.dropna(subset=needed)
    if data.empty:
        raise SourceError("No usable rows. Is weather loaded? USE_WEATHER=false runs without it.")
    return data


# --- Models ---------------------------------------------------------------------------------


def _promote(conn: psycopg.Connection, version: str) -> None:
    registry.set_champion(version)
    conn.execute(
        "UPDATE model_version SET retired_at = now() WHERE retired_at IS NULL AND promoted_at"
        " IS NOT NULL AND version <> %s",
        (version,),
    )
    conn.execute(
        "UPDATE model_version SET promoted_at = now(), retired_at = NULL WHERE version = %s",
        (version,),
    )
    conn.commit()


def _train_and_register(
    conn: psycopg.Connection, data: pd.DataFrame, metrics: dict[str, float]
) -> str:
    settings = get_settings()
    model = train(settings.model_recipe, data)
    version = registry.register(model, metrics, settings.demand_source)
    conn.execute(
        """INSERT INTO model_version (version, recipe, trained_until, comparison_mae)
           VALUES (%s, %s, %s, %s)""",
        (version, model.recipe, model.trained_until, metrics.get("comparison_mae")),
    )
    conn.commit()
    return version


def train_first(conn: psycopg.Connection, until: date | None = None) -> str:
    """Train and promote the first model. `until` lets later days serve as an honest replay."""
    with db.track_run(conn, "train"):
        last = until or _today() - timedelta(days=1)
        version = _train_and_register(conn, load_dataset(conn, HISTORY_START, last), {})
        _promote(conn, version)
    log.info("Version %s is live, trained until %s", version, last)
    return version


def rollback(conn: psycopg.Connection) -> str:
    """Make the previously live version live again."""
    row = conn.execute(
        """SELECT version FROM model_version
           WHERE promoted_at IS NOT NULL AND retired_at IS NOT NULL
           ORDER BY retired_at DESC LIMIT 1"""
    ).fetchone()
    if row is None:
        raise ValueError("There is no earlier version to go back to.")
    _promote(conn, row["version"])
    log.info("Version %s is live again", row["version"])
    return row["version"]


# --- Forecasts ------------------------------------------------------------------------------


def make_forecast(
    conn: psycopg.Connection,
    target_day: date,
    mode: str = "live",
    champion: tuple[str, object] | None = None,
) -> int:
    """Forecast one local day with the live model and both baselines."""
    source = get_settings().demand_source
    since = target_day - timedelta(days=45)
    demand = db.load_demand(conn, source, since)
    features = build_features(demand, _weather(conn, since), [target_day])
    if get_settings().use_weather and features["temperature_c"].isna().any():
        raise SourceError(f"Weather forecast is incomplete for {target_day}")
    if features["lag_4w_mean"].isna().any() or features["level_24h"].isna().any():
        raise SourceError(f"Recent demand is missing, so {target_day} cannot be forecast")

    if champion is None:
        version = registry.champion_version()
        if version is None:
            raise ValueError("No live model yet. Run the train command first.")
        champion = (version, registry.load(version))
    version, model = champion

    common = {"issue_time_utc": features["issue_time_utc"], "mode": mode, "demand_source": source}
    frames = [
        model.predict(features).assign(
            model_name="champion", role="model", model_version=version, **common
        )
    ]
    for name in BASELINES:
        frames.append(
            pd.DataFrame(
                {"yhat_mw": predict_baseline(name, features)}, index=features.index
            ).assign(model_name=name, role="baseline", **common)
        )
    rows = pd.concat(frames).reset_index(names="target_ts_utc")
    return db.insert_forecasts(conn, rows)


def replay(conn: psycopg.Connection, days: int = 30) -> None:
    """Fill the dashboard with past days, using a model trained only on days before them.

    These rows are stored as mode 'replay', never 'live'.
    """
    version = registry.champion_version()
    if version is None:
        raise ValueError("No live model yet. Run the train command first.")
    model = registry.load(version)
    start = _today() - timedelta(days=days - 1)
    if model.trained_until > start - timedelta(days=2):
        raise ValueError(f"The model has seen data up to {model.trained_until}; not a fair replay.")
    for day in _days(start, _today()):
        try:
            make_forecast(conn, day, "replay", (version, model))
        except SourceError as error:
            log.warning("Skipped %s: %s", day, error)


def _missed_days(conn: psycopg.Connection, target_day: date) -> list[date]:
    """Recent days without a forecast, for example because the scheduled job did not run."""
    stored = db.query(
        conn,
        """SELECT DISTINCT (target_ts_utc AT TIME ZONE 'Europe/Budapest')::date AS day
           FROM forecast WHERE role = 'model' AND demand_source = %s""",
        (get_settings().demand_source,),
    )["day"].tolist()
    if not stored:
        return []
    start = max(min(stored), target_day - timedelta(days=CATCH_UP_DAYS))
    return [day for day in _days(start, target_day - timedelta(days=1)) if day not in stored]


def _catch_up(conn: psycopg.Connection, days: list[date]) -> None:
    """Fill missed days as a 'replay', never as 'live', because they are made afterwards."""
    version = registry.champion_version()
    model = registry.load(version)
    for day in days:
        if model.trained_until > day - timedelta(days=2):
            log.info("Left %s empty: the live model has already seen data from that time", day)
            continue
        try:
            make_forecast(conn, day, "replay", (version, model))
            log.info("Filled the missed day %s", day)
        except SourceError as error:
            log.warning("Could not fill %s: %s", day, error)


def daily(conn: psycopg.Connection, now: datetime | None = None) -> None:
    """Ingest, validate, forecast tomorrow, check health. Scoring happens in the SQL views."""
    settings = get_settings()
    with db.track_run(conn, "daily"):
        target_day = next_target_day(now or datetime.now(UTC))
        missed = _missed_days(conn, target_day)
        ingest_weather(conn, min([target_day - timedelta(days=3), *missed]), target_day)
        # Two weeks back, so late arrivals and corrections are picked up.
        ingest_demand(conn, target_day - timedelta(days=15), target_day - timedelta(days=1))

        recent = db.load_demand(conn, settings.demand_source, target_day - timedelta(days=15))
        late = find_late_data(recent, issue_time(target_day), settings.publication_delay_hours)
        db.log_issues(conn, find_gaps(recent) + late)

        written = make_forecast(conn, target_day)
        log.info("Forecast for %s: %s new rows", target_day, written)
        if missed:
            _catch_up(conn, missed)
        monitoring.run_checks(conn)


# --- Weekly comparison ----------------------------------------------------------------------


def should_promote(new_mae: float, live_mae: float, margin: float) -> bool:
    return new_mae <= live_mae * (1 - margin)


def weekly(conn: psycopg.Connection, today: date | None = None) -> dict:
    """Challenge the live model and promote the newcomer only if it is clearly better.

    Both sides are judged on the same recent hours, and neither has trained on them: the
    challenger's data stops before the window, and the live model's forecasts were stored
    before those days happened. A winning recipe is then refitted on all data.
    """
    settings = get_settings()
    today = today or _today()
    with db.track_run(conn, "weekly"):
        window_end = today - timedelta(days=1)
        window_start = window_end - timedelta(days=settings.comparison_days - 1)
        data = load_dataset(conn, HISTORY_START, window_end)
        window = data[data["target_day"] >= window_start]
        challenger = train(settings.model_recipe, usable_for_training(data, window_start))

        stored = db.query(
            conn,
            """SELECT target_ts_utc, yhat_mw FROM v_forecast_scored
               WHERE role = 'model' AND demand_source = %s
                 AND target_date BETWEEN %s AND %s""",
            (settings.demand_source, window_start, window_end),
        )
        result = {"date": str(today), "window": [str(window_start), str(window_end)]}
        live = stored.set_index(pd.DatetimeIndex(stored["target_ts_utc"]))["yhat_mw"]
        shared = window.index.intersection(live.index)
        if len(shared) < 0.75 * 24 * settings.comparison_days:
            result |= {"decision": "keep", "reason": "too few stored forecasts to compare"}
            log.info("Weekly result: %s", result)
            return result

        actual = window.loc[shared, "actual_mw"]
        new = challenger.predict(window.loc[shared])["yhat_mw"]
        new_mae = float((new - actual).abs().mean())
        live_mae = float((live.loc[shared] - actual).abs().mean())
        naive_mae = float((window.loc[shared, "lag_7d"] - actual).abs().mean())
        result |= {
            "hours_compared": len(shared),
            "challenger_mae_mw": round(new_mae, 1),
            "live_mae_mw": round(live_mae, 1),
            "naive_weekly_mae_mw": round(naive_mae, 1),
        }
        if should_promote(new_mae, live_mae, settings.promotion_margin):
            version = _train_and_register(conn, data, {"comparison_mae": new_mae})
            _promote(conn, version)
            result |= {"decision": "promote", "version": version}
        else:
            result |= {"decision": "keep", "reason": "not better by the required margin"}
    log.info("Weekly result: %s", result)
    return result


def evaluation_data(conn: psycopg.Connection, final: bool) -> pd.DataFrame:
    """The backtest never loads the final test period, so it cannot be used by accident."""
    end = _today() - timedelta(days=1) if final else FINAL_TEST_START - timedelta(days=1)
    return load_dataset(conn, HISTORY_START, end)
