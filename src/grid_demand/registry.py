"""MLflow: experiment tracking and model versions.

The alias "champion" marks the live version. Promotion and rollback only move that alias.
"""

import tempfile
from pathlib import Path

import joblib
import mlflow
from mlflow import MlflowClient
from mlflow.exceptions import MlflowException

from .config import get_settings
from .models import ForecastModel

ALIAS = "champion"
FILE = "model.joblib"


def client() -> MlflowClient:
    settings = get_settings()
    mlflow.set_tracking_uri(settings.mlflow_tracking_uri)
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
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / FILE
            joblib.dump(model, path)
            mlflow.log_artifact(str(path), artifact_path="model")
        location = f"{run.info.artifact_uri}/model"
    try:
        api.create_registered_model(name)
    except MlflowException as error:
        if error.error_code != "RESOURCE_ALREADY_EXISTS":
            raise
    return str(api.create_model_version(name, location, run.info.run_id).version)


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
    """Only load models from your own registry: joblib files can run code when opened."""
    api = client()
    run_id = api.get_model_version(get_settings().registered_model, version).run_id
    with tempfile.TemporaryDirectory() as folder:
        return joblib.load(api.download_artifacts(run_id, f"model/{FILE}", folder))
