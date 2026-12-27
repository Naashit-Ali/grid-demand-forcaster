"""Model versions: MLflow keeps the records, PostgreSQL keeps the model files.

The alias "champion" marks the live version. Promotion and rollback only move that alias.
"""

import io
import tempfile
from urllib.parse import urlsplit, urlunsplit

import joblib
import mlflow
import psycopg
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

from . import db
from .config import get_settings
from .models import ForecastModel

ALIAS = "champion"
FILE = "model.joblib"


def _tracking_uri() -> str:
    """Turn the setting "database" into the address of a database called mlflow."""
    settings = get_settings()
    if settings.mlflow_tracking_uri != "database":
        return settings.mlflow_tracking_uri
    parts = urlsplit(settings.database_url)
    return urlunsplit(parts._replace(scheme="postgresql+psycopg", path="/mlflow"))


def _create_mlflow_database() -> None:
    with psycopg.connect(get_settings().database_url, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = 'mlflow'").fetchone():
            conn.execute("CREATE DATABASE mlflow")


def client() -> MlflowClient:
    settings = get_settings()
    uri = _tracking_uri()
    if mlflow.get_tracking_uri() != uri:
        if settings.mlflow_tracking_uri == "database":
            _create_mlflow_database()
        mlflow.set_tracking_uri(uri)
    if mlflow.get_experiment_by_name(settings.registered_model) is None:
        root = settings.mlflow_artifact_root or None
        mlflow.create_experiment(settings.registered_model, artifact_location=root)
    mlflow.set_experiment(settings.registered_model)
    return MlflowClient()


def log_experiment(run_name: str, params: dict, metrics: dict, files: list[str]) -> None:
    client()
    with mlflow.start_run(run_name=run_name):
        mlflow.log_params(params)
        mlflow.log_metrics(metrics)
        if get_settings().mlflow_tracking_uri != "database":  # that mode has no file storage
            for path in files:
                mlflow.log_artifact(path)


def register(model: ForecastModel, metrics: dict[str, float], source: str) -> str:
    """Save a model as a new version. It is not live until it is promoted."""
    api = client()
    name = get_settings().registered_model
    with mlflow.start_run(run_name=f"train-{model.recipe}") as run:
        mlflow.log_params(
            {
                "recipe": model.recipe,
                "trained_until": str(model.trained_until),
                "demand_source": source,
            }
        )
        mlflow.log_metrics(metrics)
        location = f"{run.info.artifact_uri}/model"
    try:
        api.create_registered_model(name)
    except MlflowException as error:
        if error.error_code != "RESOURCE_ALREADY_EXISTS":
            raise
    version = str(api.create_model_version(name, location, run.info.run_id).version)
    content = io.BytesIO()
    joblib.dump(model, content, compress=3)
    with db.connect() as conn:
        conn.execute(
            """INSERT INTO model_file (version, content) VALUES (%s, %s)
               ON CONFLICT (version) DO UPDATE SET content = EXCLUDED.content""",
            (version, content.getvalue()),
        )
    return version


def champion_version() -> str | None:
    try:
        found = client().get_model_version_by_alias(get_settings().registered_model, ALIAS)
    except MlflowException as error:
        if error.error_code in ("RESOURCE_DOES_NOT_EXIST", "INVALID_PARAMETER_VALUE"):
            return None  # nothing promoted yet; connection problems are raised instead
        raise
    return str(found.version)


def set_champion(version: str) -> None:
    client().set_registered_model_alias(get_settings().registered_model, ALIAS, version)


def load(version: str) -> ForecastModel:
    """Only load models from your own database: joblib files can run code when opened."""
    with db.connect() as conn:
        row = conn.execute(
            "SELECT content FROM model_file WHERE version = %s", (version,)
        ).fetchone()
    if row:
        return joblib.load(io.BytesIO(row["content"]))
    # Versions made before model files moved into PostgreSQL.
    api = client()
    run_id = api.get_model_version(get_settings().registered_model, version).run_id
    with tempfile.TemporaryDirectory() as folder:
        return joblib.load(api.download_artifacts(run_id, f"model/{FILE}", folder))
