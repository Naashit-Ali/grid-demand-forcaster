import os
from datetime import date

import pytest

from grid_demand import config, db, demo


@pytest.fixture(autouse=True)
def settings(monkeypatch, tmp_path):
    """Isolated settings, so tests never touch real data or a real model registry."""
    test_db = os.environ.get("TEST_DATABASE_URL", "postgresql://grid:grid@localhost:5432/grid_test")
    monkeypatch.setenv("DATABASE_URL", test_db)
    monkeypatch.setenv("DEMAND_SOURCE", "synthetic")
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path}/mlflow.db")
    monkeypatch.setenv("MLFLOW_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("REPORTS_DIR", str(tmp_path / "reports"))
    config.get_settings.cache_clear()
    yield config.get_settings()
    config.get_settings.cache_clear()


@pytest.fixture(scope="session")
def raw():
    weather = demo.synthetic_weather(date(2025, 9, 1), date(2026, 11, 10))
    return weather, demo.synthetic_demand(weather)


@pytest.fixture(scope="session")
def demand(raw):
    return raw[1].set_index("ts_utc")["demand_mw"]


@pytest.fixture(scope="session")
def weather(raw):
    return raw[0].groupby("valid_time_utc")[db.WEATHER_COLUMNS].mean()


@pytest.fixture
def conn(settings):
    """An empty test database. Refuses to run against anything not named *_test."""
    assert settings.database_url.split("?")[0].endswith("_test")
    with db.connect() as connection:
        connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
        db.migrate(connection)
        yield connection
