"""Dashboard. Reads PostgreSQL directly, so it needs nothing but DATABASE_URL."""

import os
from datetime import timedelta

import altair as alt
import pandas as pd
import psycopg
import streamlit as st
from psycopg.rows import dict_row

SOURCE = os.environ.get("DEMAND_SOURCE", "mavir")
CREDITS = {
    "mavir": "[MAVIR](https://www.mavir.hu), the Hungarian grid operator",
    "snapshot": "[ENTSO-E](https://transparency.entsoe.eu) and [MAVIR](https://www.mavir.hu)",
    "energy_charts": "[Energy-Charts](https://www.energy-charts.info) (CC BY 4.0)",
    "entsoe": "[ENTSO-E Transparency Platform](https://transparency.entsoe.eu)",
    "synthetic": "invented demo data",
}
BLUE, ORANGE, AQUA, INK, MUTED, GRID = (
    "#257de0", "#f47230", "#00b894", "#191919", "#666666", "#e7e7e7",
)  # fmt: skip

DAY_AXIS = alt.Axis(format="%d %b", tickCount="day", labelOverlap=True, grid=False)

st.set_page_config(page_title="Hungary electricity demand", page_icon="⚡", layout="wide")


@st.cache_data(ttl=300)
def read(sql: str, params: tuple = ()) -> pd.DataFrame:
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        cur = conn.execute(sql, params)
        df = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
    for column in df.columns:
        if column.endswith(("_utc", "_at")):
            local = pd.to_datetime(df[column], utc=True).dt.tz_convert("Europe/Budapest")
            df[column] = local.dt.tz_localize(None)  # charts then show Budapest wall-clock time
    return df


def style(chart: alt.LayerChart | alt.Chart, height: int = 320):
    return (
        chart.properties(height=height)
        .configure_view(strokeWidth=0)
        .configure_axis(
            gridColor=GRID, domainColor="#c2c2c2", tickColor="#c2c2c2",
            labelColor=MUTED, titleColor=MUTED, titleFontWeight="normal",
        )
        .configure_legend(orient="top", title=None, labelColor=MUTED, symbolStrokeWidth=3)
    )  # fmt: skip


def line_chart(df, x, y, series, colors, y_title, zero=False, tooltip_format=",.0f"):
    """Lines with a hover rule that shows every series at that moment."""
    scale = alt.Scale(domain=list(colors), range=list(colors.values()))
    hover = alt.selection_point(fields=[x], nearest=True, on="pointerover", empty=False)
    base = alt.Chart(df).encode(x=alt.X(f"{x}:T", title=None, axis=DAY_AXIS))
    lines = base.mark_line(strokeWidth=2).encode(
        y=alt.Y(f"{y}:Q", title=y_title, scale=alt.Scale(zero=zero)),
        color=alt.Color(f"{series}:N", scale=scale),
    )
    points = lines.mark_circle(size=70).encode(
        opacity=alt.condition(hover, alt.value(1), alt.value(0)),
        tooltip=[
            alt.Tooltip(f"{x}:T", title="Time", format="%a %d %b %H:%M"),
            alt.Tooltip(f"{series}:N", title="Series"),
            alt.Tooltip(f"{y}:Q", title=y_title, format=tooltip_format),
        ],
    )
    return lines + points.add_params(hover)


try:
    freshness = read("SELECT * FROM v_data_freshness")
except psycopg.Error:
    st.error("The database cannot be reached or has no tables yet. Try again in a minute.")
    st.stop()

# --- Header ---------------------------------------------------------------------------------

st.title("Tomorrow's electricity demand in Hungary")
if SOURCE == "synthetic":
    st.warning("**Demo mode.** Every number on this page is invented. It is not real demand.")

model = read(
    """SELECT version, recipe, trained_until, promoted_at FROM model_version
       WHERE promoted_at IS NOT NULL AND retired_at IS NULL ORDER BY promoted_at DESC LIMIT 1"""
)
forecasts = read(
    """SELECT f.target_ts_utc, f.model_name, f.yhat_mw, f.lower_80_mw, f.upper_80_mw, f.mode,
              f.created_at, d.demand_mw AS actual_mw
       FROM forecast f
       LEFT JOIN v_demand_hourly d ON d.ts_utc = f.target_ts_utc AND d.source = f.demand_source
       WHERE f.demand_source = %s AND f.target_ts_utc > now() - interval '60 days'
       ORDER BY f.target_ts_utc""",
    (SOURCE,),
)
if forecasts.empty or model.empty:
    st.info("No forecasts yet. Run the setup command from the README first.")
    st.stop()

live = forecasts[forecasts["model_name"] == "champion"]
scored = read(
    """SELECT model_name, abs_error_mw, inside_80, local_hour, target_date
       FROM v_forecast_scored
       WHERE demand_source = %s AND target_date > current_date - 28""",
    (SOURCE,),
)
mae = scored.groupby("model_name")["abs_error_mw"].mean()
last_day = live["target_ts_utc"].dt.date.max()
newest = live[live["target_ts_utc"].dt.date == last_day]
peak = newest.loc[newest["yhat_mw"].idxmax()]

st.caption(
    f"Model version {model['version'][0]} ({model['recipe'][0]}), trained on data up to "
    f"{model['trained_until'][0]:%d %b %Y}. Last forecast made "
    f"{live['created_at'].max():%d %b %Y at %H:%M}. All times are Budapest time."
)

if last_day < pd.Timestamp.now(tz="Europe/Budapest").date():
    st.warning(
        f"This page is out of date. The newest forecast is for {last_day:%d %b %Y}, because the "
        "daily update has not run since then."
    )

tiles = st.columns(4)
tiles[0].metric(f"Peak on {last_day:%a %d %b}", f"{peak['yhat_mw']:,.0f} MW")
tiles[1].metric("Peak hour starts", f"{peak['target_ts_utc']:%H:%M}")
if "champion" in mae:
    tiles[2].metric("Average error, 28 days", f"{mae['champion']:,.0f} MW")
    gain = 1 - mae["champion"] / mae["naive_weekly"]
    tiles[3].metric(
        "Against 'same as last week'", f"{abs(gain):.0%} {'better' if gain >= 0 else 'worse'}"
    )

# --- Forecast against actual ----------------------------------------------------------------

st.subheader("Forecast and actual demand")
days = st.segmented_control("Days shown", [3, 7, 14, 30], default=7) or 7
start = pd.Timestamp(last_day - timedelta(days=days - 1))
view = live[live["target_ts_utc"] >= start]
long = view.melt("target_ts_utc", ["actual_mw", "yhat_mw"], "series", "mw").dropna()
long["series"] = long["series"].map({"actual_mw": "Actual", "yhat_mw": "Forecast"})
band = (
    alt.Chart(view)
    .mark_area(opacity=0.18, color=BLUE)
    .encode(
        x=alt.X("target_ts_utc:T", title=None, axis=DAY_AXIS),
        y=alt.Y("lower_80_mw:Q", scale=alt.Scale(zero=False), title="MW"),
        y2="upper_80_mw:Q",
    )
)
lines = line_chart(long, "target_ts_utc", "mw", "series", {"Actual": INK, "Forecast": BLUE}, "MW")
st.altair_chart(style(band + lines, 360), width="stretch")
coverage = scored.loc[scored["model_name"] == "champion", "inside_80"].dropna()
note = "The shaded band should contain the real value 80% of the time."
if len(coverage):
    note += f" Over the last 28 days it did {coverage.mean():.0%} of the time."
if (view["mode"] == "replay").any():
    note += " Some days shown are a replay: made afterwards, by a model that had not seen them."
st.caption(note)

# --- Error ----------------------------------------------------------------------------------

NAMES = {
    "champion": ("Model", BLUE),
    "naive_weekly": ("Last week", ORANGE),
    "naive_recent": ("Latest known day", AQUA),
}
colors = dict(NAMES.values())
left, right = st.columns(2)
with left:
    st.subheader("Error over time")
    rolling = read(
        """SELECT target_date, model_name, mae_7d_mw FROM v_rolling_error
           WHERE target_date > current_date - 60 ORDER BY target_date"""
    )
    rolling["series"] = rolling["model_name"].map(lambda n: NAMES[n][0])
    rolling["target_date"] = pd.to_datetime(rolling["target_date"])
    st.altair_chart(
        style(line_chart(rolling, "target_date", "mae_7d_mw", "series", colors, "MAE, MW", True)),
        width="stretch",
    )
    st.caption("Average error over the previous 7 days. Lower is better.")
with right:
    st.subheader("Error by hour of day")
    by_hour = scored.groupby(["local_hour", "model_name"])["abs_error_mw"].mean().reset_index()
    by_hour["series"] = by_hour["model_name"].map(lambda n: NAMES[n][0])
    chart = (
        alt.Chart(by_hour)
        .mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=45))
        .encode(
            x=alt.X(
                "local_hour:Q",
                title="Hour of day",
                scale=alt.Scale(domain=[0, 23]),
                axis=alt.Axis(values=list(range(0, 24, 3)), format="02d", grid=False),
            ),
            y=alt.Y("abs_error_mw:Q", title="MAE, MW"),
            color=alt.Color(
                "series:N", scale=alt.Scale(domain=list(colors), range=list(colors.values()))
            ),
            tooltip=[
                alt.Tooltip("local_hour:Q", title="Hour"),
                alt.Tooltip("series:N", title="Series"),
                alt.Tooltip("abs_error_mw:Q", title="MAE, MW", format=",.0f"),
            ],
        )
    )
    st.altair_chart(style(chart), width="stretch")
    st.caption("Last 28 days, Budapest time.")

# --- Debrecen -------------------------------------------------------------------------------

weather = read(
    """SELECT valid_time_utc, location, temperature_c FROM weather_forecast
       WHERE valid_time_utc BETWEEN now() - interval '6 days' AND now() + interval '2 days'
         AND location IN ('Debrecen', 'Budapest') ORDER BY valid_time_utc"""
)
if weather.empty:
    st.info(
        "This version runs without weather forecasts, so the model uses only past demand and the "
        "calendar. Expect larger errors around midday, when rooftop solar changes demand."
    )
else:
    st.subheader("Debrecen: the weather behind the forecast")
    st.caption(
        "Debrecen is one of five cities whose forecast weather feeds the model. No public hourly "
        "demand figures were found for the city, so none are shown."
    )
    cities = {"Debrecen": BLUE, "Budapest": ORANGE}
    chart = line_chart(
        weather, "valid_time_utc", "temperature_c", "location", cities, "Temperature, °C",
        tooltip_format=".1f",
    )  # fmt: skip
    st.altair_chart(style(chart, 260), width="stretch")

# --- Health and tables ----------------------------------------------------------------------

st.subheader("System health")
checks = read(
    """SELECT DISTINCT ON (check_name) check_name, value, threshold, status, checked_at
       FROM monitoring_check ORDER BY check_name, checked_at DESC"""
)
LABELS = {
    "demand_age_hours": "Age of newest demand value, hours",
    "mae_vs_naive_weekly": "Model error divided by 'last week' error",
    "coverage_80": "Share of values inside the 80% band",
    "drift_demand": "Demand shift against last year (PSI)",
    "drift_temperature": "Temperature shift against last year (PSI)",
}
checks["check_name"] = checks["check_name"].replace(LABELS)
checks["status"] = checks["status"].map({"ok": "✅ OK", "warning": "⚠️ Warning"}).fillna("No data")
st.dataframe(
    checks.rename(
        columns={
            "check_name": "Check", "value": "Value", "threshold": "Limit",
            "status": "Status", "checked_at": "Checked",
        }
    ),
    hide_index=True,
    width="stretch",
)  # fmt: skip

with st.expander("Forecast table"):
    st.dataframe(
        newest[["target_ts_utc", "yhat_mw", "lower_80_mw", "upper_80_mw"]]
        .round({"yhat_mw": 0, "lower_80_mw": 0, "upper_80_mw": 0})
        .rename(
            columns={
                "target_ts_utc": "Hour", "yhat_mw": "Forecast MW",
                "lower_80_mw": "Low MW", "upper_80_mw": "High MW",
            }
        ),
        hide_index=True,
        width="stretch",
    )  # fmt: skip
with st.expander("Recent runs and data problems"):
    st.dataframe(
        read("SELECT job_name, started_at, status, message FROM pipeline_run"
             " ORDER BY id DESC LIMIT 10"),
        hide_index=True, width="stretch",
    )  # fmt: skip
    st.dataframe(
        read("SELECT check_name, ts_utc, details FROM data_quality_issue"
             " ORDER BY found_at DESC LIMIT 20"),
        hide_index=True, width="stretch",
    )  # fmt: skip

credit = f"Demand: {CREDITS.get(SOURCE, SOURCE)}."
if SOURCE != "synthetic" and not weather.empty:
    credit += " Weather: [Open-Meteo](https://open-meteo.com) (CC BY 4.0), averaged across cities."
st.caption(credit)
