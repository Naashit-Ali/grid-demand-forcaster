"""Rolling-origin backtest: stand at the start of each month, train on the past, forecast it."""

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .models import BASELINES, predict_baseline, train

RECIPES = ("ridge", "lightgbm")
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def usable_for_training(data: pd.DataFrame, first_target_day: date) -> pd.DataFrame:
    """The forecast for day T is issued on T-1 at 09:00, so T-2 is the last complete day."""
    return data[data["target_day"] <= first_target_day - timedelta(days=2)]


def backtest(data: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Predictions from every model for every hour, retraining at the start of each month."""
    results = []
    for month in pd.period_range(start, end, freq="M"):
        first = max(month.start_time.date(), start)
        last = min(month.end_time.date(), end)
        test = data[(data["target_day"] >= first) & (data["target_day"] <= last)]
        if test.empty:
            continue
        past = usable_for_training(data, first)
        scale = (past["actual_mw"] - past["lag_7d"]).abs().mean()
        base = test[["target_day", "hour", "day_of_week", "is_holiday", "actual_mw"]]

        for name in BASELINES:
            results.append(
                base.assign(model=name, yhat_mw=predict_baseline(name, test), scale=scale)
            )
        for recipe in RECIPES:
            predicted = train(recipe, past).predict(test)
            results.append(base.assign(model=recipe, scale=scale, **predicted))
    return pd.concat(results)


def summarise(predictions: pd.DataFrame) -> pd.DataFrame:
    """MASE below 1 means better than 'same hour last week' was on the training period."""
    rows = {}
    for name, group in predictions.groupby("model", sort=False):
        error = group["yhat_mw"] - group["actual_mw"]
        row = {
            "mae_mw": error.abs().mean(),
            "mape_pct": (error.abs() / group["actual_mw"]).mean() * 100,
            "rmse_mw": np.sqrt((error**2).mean()),
            "mase": (error.abs() / group["scale"]).mean(),
        }
        if "lower_80_mw" in group and group["lower_80_mw"].notna().any():
            inside = group["actual_mw"].between(group["lower_80_mw"], group["upper_80_mw"])
            row["coverage_80"] = inside.mean()
            row["interval_width_mw"] = (group["upper_80_mw"] - group["lower_80_mw"]).mean()
        rows[name] = row
    return pd.DataFrame(rows).T


def mae_by(predictions: pd.DataFrame, column: str) -> pd.DataFrame:
    error = (predictions["yhat_mw"] - predictions["actual_mw"]).abs()
    keys = [predictions[column].to_numpy(), predictions["model"].to_numpy()]
    table = error.groupby(keys).mean().unstack()
    table.index.name = column
    return table[list(dict.fromkeys(predictions["model"]))]


def _markdown(table: pd.DataFrame, digits: int = 1) -> str:
    text = table.map(lambda v: "-" if pd.isna(v) else f"{v:.{digits}f}")
    header = f"| {table.index.name or 'model'} | " + " | ".join(map(str, table.columns)) + " |"
    lines = [header, "|" + "---|" * (len(table.columns) + 1)]
    return "\n".join(lines + [f"| {i} | " + " | ".join(r) + " |" for i, r in text.iterrows()])


def write_report(predictions: pd.DataFrame, name: str, source: str, folder: str) -> str:
    """Save the measured results as JSON for machines and Markdown for people."""
    summary = summarise(predictions)
    best = summary["mae_mw"].idxmin()
    best_baseline = summary.loc[list(BASELINES), "mae_mw"].min()
    if best in BASELINES:
        verdict = "**No model beat the best baseline.**"
    else:
        gain = 1 - summary.loc[best, "mae_mw"] / best_baseline
        verdict = f"Lowest MAE: `{best}`, {gain:.1%} below the best baseline."
    days = predictions["target_day"]

    weekday = mae_by(predictions, "day_of_week").rename(index=dict(enumerate(WEEKDAYS)))
    holiday = mae_by(predictions, "is_holiday").rename(index={0: "ordinary day", 1: "holiday"})
    holiday_count = days[predictions["is_holiday"] == 1].nunique()
    warning = "> **Synthetic demo data. Not real results.**\n\n" if source == "synthetic" else ""
    text = "\n\n".join(
        [
            f"# {name.replace('_', ' ').capitalize()}",
            f"{warning}Source: {source}. Days: {days.min()} to {days.max()}. {verdict}",
            _markdown(summary, 2),
            f"## MAE by day type\n\n{holiday_count} holidays in this period.",
            _markdown(holiday),
            "## MAE by weekday",
            _markdown(weekday),
            "## MAE by hour (local time)",
            _markdown(mae_by(predictions, "hour")),
        ]
    )
    path = Path(folder)
    path.mkdir(parents=True, exist_ok=True)
    (path / f"{name}.md").write_text(text + "\n")
    payload = {
        "source": source,
        "first_day": str(days.min()),
        "last_day": str(days.max()),
        "models": json.loads(summary.to_json(orient="index")),
    }
    (path / f"{name}.json").write_text(json.dumps(payload, indent=2) + "\n")
    return text
