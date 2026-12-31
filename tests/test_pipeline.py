"""Database, jobs and API together, on a real PostgreSQL test database."""

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from grid_demand import config, db, demo, jobs, registry
from grid_demand.api import app
from grid_demand.sources import SourceError
from grid_demand.timeutils import issue_time, target_hours


def rows(ts: str, values: list[float], minutes: int = 15) -> pd.DataFrame:
    index = pd.date_range(ts, periods=len(values), freq=f"{minutes}min", tz="UTC")
    return pd.DataFrame({"ts_utc": index, "interval_minutes": minutes, "demand_mw": values})


def test_upsert_is_safe_to_repeat_and_keeps_first_seen(conn):
    first = rows("2026-01-01", [4000, 4000, 4000, 4000])
    db.upsert_demand(conn, "synthetic", first)
    seen = db.query(conn, "SELECT min(first_seen_at) AS t FROM demand_observation")["t"][0]
    db.upsert_demand(conn, "synthetic", rows("2026-01-01", [4000, 4000, 4000, 4400]))
    table = db.query(conn, "SELECT * FROM demand_observation ORDER BY ts_utc")
    assert len(table) == 4
    assert (table["first_seen_at"] == seen).all()
    assert db.load_demand(conn, "synthetic").tolist() == [4100]


def test_incomplete_hours_are_hidden(conn):
    db.upsert_demand(conn, "synthetic", rows("2026-01-01", [4000] * 7))
    assert len(db.load_demand(conn, "synthetic")) == 1


def test_failed_job_is_recorded(conn):
    with pytest.raises(RuntimeError), db.track_run(conn, "daily"):
        raise RuntimeError("secret detail")
    run = db.query(conn, "SELECT status, message FROM pipeline_run").iloc[0]
    assert (run["status"], run["message"]) == ("failed", "RuntimeError")


@pytest.fixture
def filled(conn, raw):
    weather, demand = raw
    db.upsert_weather(conn, weather)
    db.upsert_demand(conn, "synthetic", demand)
    return conn


def test_whole_life_of_a_model(filled, monkeypatch):
    conn, today = filled, date(2026, 11, 5)
    monkeypatch.setattr(jobs, "HISTORY_START", date(2025, 10, 1))
    monkeypatch.setattr(jobs, "_today", lambda: today)

    first = jobs.train_first(conn, today - timedelta(days=32))
    jobs.replay(conn, 30)
    modes = db.query(conn, "SELECT DISTINCT mode FROM forecast")["mode"].tolist()
    assert modes == ["replay"]

    # The 25-hour day has 25 forecasts per model.
    long_day = db.query(
        conn,
        "SELECT count(*) AS n FROM forecast WHERE model_name = 'champion'"
        " AND target_ts_utc = ANY(%s)",
        (list(target_hours(date(2026, 10, 25)).to_pydatetime()),),
    )
    assert long_day["n"][0] == 25

    # Too small a gain keeps the live model; a very lax margin promotes the challenger.
    monkeypatch.setattr(jobs, "should_promote", lambda *_: False)
    assert jobs.weekly(conn)["decision"] == "keep"
    assert registry.champion_version() == first
    monkeypatch.setattr(jobs, "should_promote", lambda *_: True)
    second = jobs.weekly(conn)["version"]
    assert registry.champion_version() == second != first

    assert jobs.rollback(conn) == first
    assert registry.champion_version() == first
    live = db.query(
        conn,
        "SELECT version FROM model_version WHERE promoted_at IS NOT NULL AND retired_at IS NULL",
    )
    assert live["version"].tolist() == [first]

    # Daily job: 24 hours x 3 models, and a rerun must not rewrite anything.
    now = datetime(2026, 11, 5, 8, 7, tzinfo=UTC)
    jobs.daily(conn, now)
    tomorrow = "SELECT * FROM forecast WHERE mode = 'live' ORDER BY model_name, target_ts_utc"
    before = db.query(conn, tomorrow)
    assert len(before) == 72
    assert (before["issue_time_utc"] == issue_time(date(2026, 11, 6))).all()
    jobs.daily(conn, now + timedelta(hours=2))
    pd.testing.assert_frame_equal(before, db.query(conn, tomorrow))

    # Three days later: the two days nobody forecast are filled in, and marked as made afterwards.
    jobs.daily(conn, now + timedelta(days=3))
    days = db.query(
        conn,
        """SELECT DISTINCT target_date::text AS day, mode FROM v_forecast_scored
           WHERE role = 'model' AND target_date > '2026-11-05' ORDER BY day""",
    )
    assert list(days.itertuples(index=False, name=None)) == [
        ("2026-11-06", "live"),
        ("2026-11-07", "replay"),
        ("2026-11-08", "replay"),
        ("2026-11-09", "live"),
    ]

    # The API returns what was stored.
    api = TestClient(app)
    body = api.get("/forecast", params={"day": "2026-11-06"}).json()
    assert len(body["hours"]) == 24
    assert body["hours"][0]["target_ts_utc"] == "2026-11-05T23:00:00Z"
    assert body["model_version"] == first
    assert len(api.get("/metrics", params={"days": 365}).json()["models"]) == 3
    assert api.get("/model-info").json()["version"] == first
    assert api.get("/forecast", params={"day": "2020-01-01"}).status_code == 404


def test_replay_refuses_days_the_model_has_seen(filled, monkeypatch):
    today = date(2026, 11, 5)
    monkeypatch.setattr(jobs, "HISTORY_START", date(2025, 10, 1))
    monkeypatch.setattr(jobs, "_today", lambda: today)
    jobs.train_first(filled, today - timedelta(days=5))
    with pytest.raises(ValueError, match="fair replay"):
        jobs.replay(filled, 30)


def test_missing_weather_stops_the_forecast(filled):
    with pytest.raises(SourceError, match="Weather"):
        jobs.make_forecast(filled, date(2026, 11, 20))


def test_api_without_data(conn):
    api = TestClient(app)
    assert api.get("/health").status_code == 503
    assert api.get("/forecast").status_code == 404
    assert api.get("/model-info").status_code == 404


def test_demo_data_is_repeatable():
    a, b = (demo.synthetic_weather(date(2026, 1, 1), date(2026, 1, 3)) for _ in range(2))
    pd.testing.assert_frame_equal(a, b)


def test_pipeline_runs_without_weather(conn, raw, monkeypatch, tmp_path):
    """Import a file, train and forecast with demand history and calendar only."""
    monkeypatch.setenv("DEMAND_SOURCE", "snapshot")
    monkeypatch.setenv("USE_WEATHER", "false")
    config.get_settings.cache_clear()
    monkeypatch.setattr(jobs, "HISTORY_START", date(2025, 10, 1))
    path = tmp_path / "demand.csv"
    raw[1].to_csv(path, index=False)
    assert jobs.import_snapshot(conn, str(path)) == len(raw[1])
    version = jobs.train_first(conn, date(2026, 11, 1))
    assert "temperature_c" not in registry.load(version).features
    assert jobs.make_forecast(conn, date(2026, 11, 5), "replay") == 72


def test_model_survives_without_local_files(conn, raw, monkeypatch, tmp_path):
    """GitHub's runners start empty, so a model must come back from the database alone."""
    monkeypatch.setattr(jobs, "HISTORY_START", date(2025, 10, 1))
    db.upsert_weather(conn, raw[0])
    db.upsert_demand(conn, "synthetic", raw[1])
    version = jobs.train_first(conn, date(2026, 11, 1))
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "sqlite:///" + str(tmp_path / "empty.db"))
    config.get_settings.cache_clear()
    assert registry.load(version).trained_until == date(2026, 11, 1)
