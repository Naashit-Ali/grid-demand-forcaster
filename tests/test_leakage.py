"""The most important tests here: nothing published after 09:00 may affect a forecast."""

from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

from grid_demand import config
from grid_demand.evaluation import usable_for_training
from grid_demand.features import FEATURES, add_actuals, build_features
from grid_demand.sources import open_meteo
from grid_demand.timeutils import issue_time, target_hours

DAYS = [date(2026, 1, 14), date(2026, 3, 29), date(2026, 3, 30), date(2026, 10, 25)]


@pytest.mark.parametrize("day", DAYS)
def test_corrupting_unpublished_demand_changes_nothing(demand, weather, day):
    cutoff = issue_time(day)
    published = demand.index + pd.Timedelta(hours=2) <= cutoff  # hour ends, then 1 hour delay
    corrupted = demand.where(published, 1e9)
    deleted = demand[published]

    expected = build_features(demand, weather, [day])
    pd.testing.assert_frame_equal(expected, build_features(corrupted, weather, [day]))
    pd.testing.assert_frame_equal(expected, build_features(deleted, weather, [day]))


def test_the_newest_published_hour_is_used(demand, weather):
    """The opposite check: the rule is not stricter than it needs to be."""
    day = date(2026, 1, 14)
    changed = demand.copy()
    changed.loc[issue_time(day) - pd.Timedelta(hours=2)] += 1000
    before, after = (build_features(d, weather, [day]) for d in (demand, changed))
    assert (before["level_24h"] != after["level_24h"]).all()


def test_same_hour_yesterday_exists_only_for_the_first_eight_hours(demand, weather):
    day = date(2026, 1, 14)
    row = build_features(demand, weather, [day])
    yesterday = demand.reindex(target_hours(day) - pd.Timedelta(days=1)).to_numpy()
    assert np.isclose(row["lag_recent"], yesterday).tolist() == [True] * 8 + [False] * 16


def test_building_many_days_equals_building_one(demand, weather):
    days = [date(2026, 3, 20) + timedelta(days=i) for i in range(15)]
    together = build_features(demand, weather, days)
    alone = pd.concat([build_features(demand, weather, [d]) for d in days])
    pd.testing.assert_frame_equal(together, alone, check_freq=False)


def test_training_stops_two_days_before_the_first_target(demand, weather):
    days = [date(2026, 1, 1) + timedelta(days=i) for i in range(20)]
    data = add_actuals(build_features(demand, weather, days), demand)
    first_target = date(2026, 1, 15)
    past = usable_for_training(data, first_target)
    assert past["target_day"].max() == date(2026, 1, 13)
    assert past.index.max() < issue_time(first_target)


def test_actuals_and_identifiers_are_not_features():
    assert not {"actual_mw", "target_day", "issue_time_utc"} & set(FEATURES)


@pytest.mark.parametrize("day", DAYS)
def test_weather_was_predicted_before_the_cutoff(day):
    """previous_day2 is made 48 h ahead. Allow 6 h for the weather model to be published."""
    assert open_meteo.SUFFIX == "_previous_day2"
    made = target_hours(day) - pd.Timedelta(hours=48)
    assert (made + pd.Timedelta(hours=6) <= issue_time(day)).all()


def test_a_slower_source_uses_only_older_demand(demand, weather, monkeypatch):
    """Energy-Charts publishes hours later than MAVIR, so its cutoff must move back too."""
    monkeypatch.setenv("DEMAND_SOURCE", "energy_charts")
    config.get_settings.cache_clear()
    assert config.get_settings().publication_delay_hours == 4
    for day in DAYS:
        published = demand[demand.index + pd.Timedelta(hours=5) <= issue_time(day)]
        features = build_features(published, weather, [day])
        assert features["level_24h"].notna().all()
        pd.testing.assert_frame_equal(features, build_features(demand, weather, [day]))
