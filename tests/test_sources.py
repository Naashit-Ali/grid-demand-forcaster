"""Parsers and data checks. The payloads follow the documented formats, with made-up values."""

import io

import httpx
import pandas as pd
import pytest

from grid_demand import sources
from grid_demand.config import LOCATIONS
from grid_demand.sources import SourceError, energy_charts, entsoe, mavir, open_meteo
from grid_demand.validate import clean_demand, find_gaps, find_late_data


def energy_payload(**changes) -> dict:
    return {
        "unit": "MW",
        "interval_minutes": 15,
        "series": [{"id": "solar", "name": "Solar"}, {"id": "load", "name": "Load"}],
        "data": [
            {"timestamp": "2026-10-25T02:45:00+02:00", "values": {"solar": 0, "load": 4000}},
            {"timestamp": "2026-10-25T02:00:00+01:00", "values": {"solar": 0, "load": 4100}},
            {"timestamp": "2026-10-25T02:15:00+01:00", "values": {"solar": 0, "load": None}},
        ],
    } | changes


def test_energy_charts_keeps_both_passes_of_the_repeated_hour():
    df = energy_charts.parse(energy_payload())
    expected = pd.to_datetime(["2026-10-25 00:45", "2026-10-25 01:00"], utc=True)
    assert df["ts_utc"].tolist() == list(expected)
    assert df["demand_mw"].tolist() == [4000, 4100]  # null means "not published yet"


def test_energy_charts_stops_when_load_is_missing():
    with pytest.raises(SourceError, match="Residual"):
        energy_charts.parse(energy_payload(series=[{"id": "x", "name": "Residual load"}]))


def test_entsoe_fills_points_left_out_by_the_compact_format():
    xml = """<GL_MarketDocument xmlns="urn:test"><TimeSeries><Period>
      <timeInterval><start>2026-01-01T23:00Z</start><end>2026-01-02T00:00Z</end></timeInterval>
      <resolution>PT15M</resolution>
      <Point><position>1</position><quantity>5000</quantity></Point>
      <Point><position>3</position><quantity>5200</quantity></Point>
    </Period></TimeSeries></GL_MarketDocument>"""
    assert entsoe.parse(xml)["demand_mw"].tolist() == [5000, 5000, 5200, 5200]


def test_entsoe_reports_the_reason_for_no_data():
    xml = """<Acknowledgement_MarketDocument xmlns="urn:test"><Reason><code>999</code>
      <text>No matching data found</text></Reason></Acknowledgement_MarketDocument>"""
    with pytest.raises(SourceError, match="No matching data"):
        entsoe.parse(xml)


def test_open_meteo_maps_cities_in_order():
    def block(value):
        hourly = {name + open_meteo.SUFFIX: [value] for name in open_meteo.VARIABLES}
        return {"hourly": {"time": ["2026-12-26T00:00"], **hourly}}

    df = open_meteo.parse([block(float(i)) for i in range(len(LOCATIONS))])
    assert df.set_index("location")["temperature_c"]["Debrecen"] == 1.0


def _fake_server(monkeypatch, statuses):
    calls = []

    def fake_get(url, **_kwargs):
        status = statuses[min(len(calls), len(statuses) - 1)]
        calls.append(status)
        return httpx.Response(status, json={}, request=httpx.Request("GET", url))

    monkeypatch.setattr(sources.httpx, "get", fake_get)
    monkeypatch.setattr(sources._get.retry, "sleep", lambda _seconds: None)
    return calls


def test_temporary_failures_are_retried(monkeypatch):
    calls = _fake_server(monkeypatch, [503, 429, 200])
    assert sources.get("https://example.test", {}).status_code == 200
    assert calls == [503, 429, 200]


def test_errors_never_show_the_token(monkeypatch):
    calls = _fake_server(monkeypatch, [401])
    with pytest.raises(SourceError) as error:
        sources.get("https://example.test", {"securityToken": "secret"})
    assert "secret" not in str(error.value)
    assert calls == [401]  # a wrong token is not worth retrying


def test_cleaning_drops_duplicates_and_impossible_values():
    times = pd.to_datetime(["2026-01-01 00:00", "2026-01-01 00:00", "2026-01-01 01:00"], utc=True)
    raw = pd.DataFrame({"ts_utc": times, "interval_minutes": 60, "demand_mw": [4000, 4100, 0]})
    clean, issues = clean_demand(raw)
    assert clean["demand_mw"].tolist() == [4100]
    assert [name for name, *_ in issues] == ["duplicate", "unrealistic_value"]


def test_gaps_and_late_data_are_reported():
    index = pd.date_range("2026-01-01", periods=10, freq="h", tz="UTC").delete([3, 4, 7])
    demand = pd.Series(4000.0, index=index)
    assert [d for *_, d in find_gaps(demand)] == ["2 hour(s) missing", "1 hour(s) missing"]
    newest = demand.index.max()
    assert find_late_data(demand, newest + pd.Timedelta(hours=2), 1) == []
    assert len(find_late_data(demand, newest + pd.Timedelta(hours=3), 1)) == 1


def test_mavir_reads_its_excel_file():
    file = io.BytesIO()
    pd.DataFrame(
        {
            "Időpont": ["2026.11.28 00:15:53 +0100", "2026.11.28 00:30:53 +0100"],
            mavir.LOAD_COLUMN: [5526.2, None],  # empty means "not measured yet"
        }
    ).to_excel(file, index=False)
    df = mavir.parse(file.getvalue())
    assert df["ts_utc"].tolist() == [pd.Timestamp("2026-11-27 23:15", tz="UTC")]
    assert df["demand_mw"].tolist() == [5526.2]


def test_mavir_stops_when_the_column_is_missing():
    file = io.BytesIO()
    pd.DataFrame({"Időpont": ["2026.11.28 00:15:53 +0100"]}).to_excel(file, index=False)
    with pytest.raises(SourceError, match="file changed"):
        mavir.parse(file.getvalue())


def test_a_single_bad_reading_is_dropped_but_a_normal_ramp_is_not():
    """These are the real MAVIR values around the meter error of 17 October 2024."""
    values = [5766, 5790, 8266, 5712, 5622, 5593, 5547]
    ramp = [4000 + 200 * i for i in range(12)]
    for demand, dropped in ((values, 1), (ramp, 0)):
        times = pd.date_range("2024-10-17 05:00", periods=len(demand), freq="15min", tz="UTC")
        raw = pd.DataFrame({"ts_utc": times, "interval_minutes": 15, "demand_mw": demand})
        clean, issues = clean_demand(raw)
        assert len(demand) - len(clean) == len(issues) == dropped


def test_energy_charts_picks_load_and_not_residual_load():
    """Series ids as really returned for Hungary on 27 December 2026."""
    series = [{"id": "residual_load", "name": "Residual load"}, {"id": "load", "name": "Load"}]
    row = {"timestamp": "2026-12-26T00:00:00+01:00", "values": {"residual_load": 1, "load": 4403}}
    assert energy_charts.parse(energy_payload(series=series, data=[row]))["demand_mw"][0] == 4403
