"""All settings in one place. Secrets come from environment variables or a local .env file."""

from datetime import date
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

TIMEZONE = "Europe/Budapest"
ISSUE_HOUR = 9  # forecasts use only what was known at 09:00 local time

# (latitude, longitude, weight). Weights are rough relative populations and only shape
# the national average, so they do not need to be exact.
LOCATIONS: dict[str, tuple[float, float, float]] = {
    "Budapest": (47.50, 19.04, 1.70),
    "Debrecen": (47.53, 21.63, 0.20),
    "Szeged": (46.25, 20.15, 0.16),
    "Pecs": (46.07, 18.23, 0.14),
    "Gyor": (47.68, 17.63, 0.13),
}

# Evaluation periods. The final test is opened once, after all model choices are made.
HISTORY_START = date(2024, 2, 1)
BACKTEST_START = date(2025, 7, 1)
BACKTEST_END = date(2026, 6, 30)
FINAL_TEST_START = date(2026, 7, 1)

# Plausible hourly demand for the whole country. Values outside are treated as errors.
MIN_DEMAND_MW = 1_500.0
MAX_DEMAND_MW = 10_000.0
MAX_SPIKE_MW = 1_000.0


# Hours until demand is public, where it is more than the usual one hour. On 27 December 2026
# Energy-Charts was 3 hours behind, MAVIR about 15 minutes.
SLOW_SOURCES = {"energy_charts": 4}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://grid:grid@localhost:5432/grid"
    # mavir | energy_charts | entsoe download data. snapshot reads a file you import yourself.
    # synthetic is invented demo data.
    demand_source: str = "mavir"
    use_weather: bool = True  # false trains on demand history and calendar only
    entsoe_api_token: str = ""
    publication_delay_hours: int = 1  # demand for an hour is public this long after it ends

    # "database" keeps MLflow's records in a second database on the same PostgreSQL server.
    mlflow_tracking_uri: str = "sqlite:///mlflow.db"
    mlflow_artifact_root: str = ""  # only for a local store; leave empty for a hosted server
    registered_model: str = "grid-demand"

    model_recipe: str = "ridge"  # ridge | lightgbm. Ridge won the backtest on real data
    promotion_margin: float = 0.02  # a new model must cut MAE by at least 2%
    comparison_days: int = 28
    reports_dir: str = "reports"

    @model_validator(mode="after")
    def use_delay_of_source(self) -> "Settings":
        """Training must assume the same delay as live use. An explicit setting wins."""
        if "publication_delay_hours" not in self.model_fields_set:
            self.publication_delay_hours = SLOW_SOURCES.get(self.demand_source, 1)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
