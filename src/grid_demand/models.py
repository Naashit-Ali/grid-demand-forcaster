"""Baselines, two model recipes and 80% prediction intervals."""

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import FEATURES

CALIBRATION_BLOCKS = 6  # six blocks of 60 days cover all seasons
CALIBRATION_DAYS = 60
MIN_TRAINING_DAYS = 60
BASELINES = {
    "naive_recent": "lag_recent",  # same hour yesterday where public, else two days back
    "naive_weekly": "lag_7d",  # same hour last week
}


def predict_baseline(name: str, features: pd.DataFrame) -> np.ndarray:
    """If the wanted value is missing, use the average of the same hour in recent weeks."""
    return features[BASELINES[name]].fillna(features["lag_4w_mean"]).to_numpy()


class HourlyRidge:
    """A separate linear model per hour of day, because 03:00 and 18:00 behave differently."""

    def fit(self, x: pd.DataFrame, y: pd.Series) -> "HourlyRidge":
        self.models_ = {}
        for hour, rows in self._encode(x).groupby(x["hour"]):
            model = make_pipeline(
                SimpleImputer(keep_empty_features=True), StandardScaler(), Ridge(alpha=10.0)
            )
            self.models_[hour] = model.fit(rows, y.loc[rows.index])
        return self

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        out = pd.Series(np.nan, index=x.index)
        for hour, rows in self._encode(x).groupby(x["hour"]):
            out.loc[rows.index] = self.models_[hour].predict(rows)
        return out.to_numpy()

    @staticmethod
    def _encode(x: pd.DataFrame) -> pd.DataFrame:
        """Weekdays are labels, not amounts, so each gets its own yes/no column."""
        encoded = x.drop(columns=["hour", "day_of_week"])
        for day in range(7):
            encoded[f"weekday_{day}"] = (x["day_of_week"] == day).astype(float)
        return encoded


def make_estimator(recipe: str):
    if recipe == "ridge":
        return HourlyRidge()
    if recipe == "lightgbm":
        # Small trees and slow learning, because two to three years is not much data.
        return LGBMRegressor(
            n_estimators=600,
            learning_rate=0.03,
            num_leaves=31,
            min_child_samples=40,
            subsample=0.8,
            subsample_freq=1,
            colsample_bytree=0.7,
            reg_lambda=5.0,
            random_state=42,
            n_jobs=-1,
            verbosity=-1,
        )
    raise ValueError(f"Unknown recipe: {recipe}")


@dataclass
class ForecastModel:
    """Everything needed to forecast: the estimator and the size of its usual errors."""

    recipe: str
    estimator: object
    lower_error: dict[int, float]
    upper_error: dict[int, float]
    trained_until: date
    features: list[str]

    def predict(self, features: pd.DataFrame) -> pd.DataFrame:
        yhat = self.estimator.predict(features[self.features])
        hour = features["hour"]
        return pd.DataFrame(
            {
                "yhat_mw": yhat,
                "lower_80_mw": yhat + hour.map(self.lower_error).to_numpy(),
                "upper_80_mw": yhat + hour.map(self.upper_error).to_numpy(),
            },
            index=features.index,
        )


def _error_range(hour: pd.Series, error: pd.Series) -> tuple[dict, dict]:
    """10th and 90th percentile of the error for each hour, pooled with its two neighbours."""
    lower, upper = {}, {}
    for h in range(24):
        nearby = error[hour.isin([(h - 1) % 24, h, (h + 1) % 24])]
        lower[h], upper[h] = np.quantile(nearby, [0.1, 0.9])
    return lower, upper


def train(recipe: str, data: pd.DataFrame) -> ForecastModel:
    """Fit on everything, after measuring honest errors over the past year.

    The year is cut into blocks. Each block is forecast by a model trained only on earlier days,
    because errors on training days are far too small. A full year matters: with only the last
    8 weeks, a band sized in autumn was wrong in winter (76% instead of 80% on real data).
    """
    last_day = data["target_day"].max()
    # Without weather data those columns are empty, so the model leaves them out.
    used = [name for name in FEATURES if data[name].notna().any()]
    hours, errors = [], []
    for block in range(CALIBRATION_BLOCKS, 0, -1):
        start = last_day - timedelta(days=block * CALIBRATION_DAYS)
        end = start + timedelta(days=CALIBRATION_DAYS)
        older = data[data["target_day"] <= start]
        unseen = data[(data["target_day"] > start) & (data["target_day"] <= end)]
        if older["target_day"].nunique() < MIN_TRAINING_DAYS or unseen.empty:
            continue
        draft = make_estimator(recipe).fit(older[used], older["actual_mw"])
        hours.append(unseen["hour"])
        errors.append(unseen["actual_mw"] - draft.predict(unseen[used]))
    if not errors:
        raise ValueError("Not enough history: at least about four months are needed.")

    lower, upper = _error_range(pd.concat(hours), pd.concat(errors))
    final = make_estimator(recipe).fit(data[used], data["actual_mw"])
    return ForecastModel(recipe, final, lower, upper, last_day, used)
