from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from grid_demand.evaluation import backtest, summarise, write_report
from grid_demand.features import add_actuals, build_features
from grid_demand.jobs import should_promote
from grid_demand.models import train
from grid_demand.monitoring import psi


@pytest.fixture(scope="module")
def data(demand, weather):
    days = [date(2025, 10, 1) + timedelta(days=i) for i in range(400)]
    return add_actuals(build_features(demand, weather, days), demand)


def test_metrics_match_a_hand_calculation():
    rows = pd.DataFrame(
        {
            "model": "m", "actual_mw": [100.0, 100.0], "yhat_mw": [103.0, 96.0],
            "scale": 7.0, "lower_80_mw": [99.0, 101.0], "upper_80_mw": [105.0, 103.0],
        }
    )  # fmt: skip
    result = summarise(rows).loc["m"]
    assert result["mae_mw"] == 3.5
    assert result["rmse_mw"] == pytest.approx(np.sqrt(12.5))
    assert result["mase"] == 0.5
    assert result["coverage_80"] == 0.5


@pytest.mark.parametrize("recipe", ["ridge", "lightgbm"])
def test_models_train_on_the_past_and_give_ordered_intervals(data, recipe):
    past = data[data["target_day"] < date(2026, 9, 1)]
    future = data[data["target_day"] >= date(2026, 9, 3)]
    out = train(recipe, past).predict(future)
    assert (out["lower_80_mw"] < out["yhat_mw"]).all()
    assert (out["yhat_mw"] < out["upper_80_mw"]).all()


def test_backtest_and_report(data, tmp_path):
    result = backtest(data, date(2026, 9, 15), date(2026, 10, 31))
    assert result["target_day"].min() == date(2026, 9, 15)
    assert result.groupby("model").size().nunique() == 1  # every model scored on the same hours
    text = write_report(result, "backtest", "synthetic", str(tmp_path))
    assert "Not real results" in text


def test_report_admits_when_no_model_beats_the_baseline(data, tmp_path):
    result = backtest(data, date(2026, 10, 1), date(2026, 10, 31))
    result.loc[result["model"].isin(["ridge", "lightgbm"]), "yhat_mw"] += 5000
    text = write_report(result, "backtest", "entsoe", str(tmp_path))
    assert "No model beat the best baseline" in text


def test_promotion_needs_the_full_margin():
    assert should_promote(98.0, 100.0, 0.02)
    assert not should_promote(98.1, 100.0, 0.02)


def test_psi_is_small_for_equal_and_large_for_shifted_data():
    rng = np.random.default_rng(0)
    same = pd.Series(rng.normal(size=2000)), pd.Series(rng.normal(size=2000))
    assert psi(*same) < 0.05
    assert psi(same[0], same[1] + 2) > 0.25
