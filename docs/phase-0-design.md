# Phase 0: data check and design

Checked on 25 December 2026, before any code was written. Kept as a record.

**Changed while building:**

- **Demand:** MAVIR is now the default source. Energy-Charts was unavailable on 25 and 26 December, and
  MAVIR publishes the same quantity without a key.
- **Weather:** Previous Runs `_previous_day2` instead of Single Runs. It needs about 12 requests for the
  whole history instead of about 1,000, and training and daily use read the same product. The price is
  a slightly older forecast for some hours.
- **Repository:** fewer, flatter modules than listed in section 5.
- **Schema:** no `calendar_day` table, because the `holidays` package already covers moved working
  Saturdays. A `monitoring_check` table was added.

**Goal of this phase:** prove the data can support an honest 09:00 forecast, then fix the design before writing code.

## Key concepts

- **Issue time:** the moment a forecast is made. Ours is 09:00 Europe/Budapest on day D, for every hour of day D+1.
- **Data leakage:** using information that did not exist at the issue time. It makes a backtest look good and the live system look bad.
- **Point-in-time data:** data stored with *when it became known*, not only the hour it describes.
- **Rolling-origin backtest:** pretend it is 09:00 on many past days, forecast each time, and average the errors.
- **Champion and challenger:** the live model stays until a new one beats it by a set margin.

## 1. Data sources

### Demand

| | Energy-Charts API | ENTSO-E Transparency Platform |
|---|---|---|
| Access | No key | Free account, then an email to request API access. Up to 3 working days |
| Format | JSON | XML |
| Hungary | `hu` is an accepted country code | Yes, by bidding zone code |
| Data | `/v2/public_power`; `/v2/public_power_forecast` with `production_type=load`, `forecast_type=day-ahead` | Actual load: `documentType=A65`, `processType=A16`. Day-ahead load forecast is item 6.1.B |
| History | **Not confirmed.** Responses carry `available_from` | Maximum one year per request. Start date for Hungary **not confirmed** |
| Publication delay | **Not documented** | Rule: at most 1 hour after the hour ends. Real delay not measured |
| Limits | 2 requests/minute, burst of 4, on the v1 spec (third-party copy). May drop under load | 400 requests/minute per token |
| Licence | CC BY 4.0 with credit, unless a response's `license` field says otherwise | Actual load is reported as **not** on the free re-use list, so republishing needs the data owner's agreement. The load *forecast* is on the list |

**Recommendation: Energy-Charts, with ENTSO-E as plan B.**

The deciding reason is the licence. The public dashboard will display actual demand. Energy-Charts allows that with credit.

This is conditional. On 25 December 2026 the API returned `503 Service Unavailable` on both data requests I checked, so no Hungarian response has been seen. Before any ingestion code, Phase 2 starts with a probe that must confirm:

1. a load series exists for `hu`, and its exact id
2. history reaches at least March 2024, with few gaps
3. the resolution (15 or 60 minutes) and whether it changes over time
4. the real publication delay, measured over several mornings
5. the `license` value in the Hungarian response

If a check fails, we use ENTSO-E and do not publish raw actual values until the re-use question is settled. Request the ENTSO-E token now, because of the wait.

**Useful benchmark:** the grid operator's own day-ahead load forecast. It may be published after 09:00, so it is a comparison line only and never a feature.

### Weather: Open-Meteo

| Option | What it returns | Archive | Safe at 09:00? |
|---|---|---|---|
| Historical Weather | Observed or reanalysed weather | Long | **No.** Not a forecast |
| Previous Runs, `_previous_day1` | Value predicted 24 h before each hour | Most models from January 2024 | **No.** See below |
| Previous Runs, `_previous_day2` | Value predicted 48 h before each hour | Most models from January 2024 | Yes |
| **Single Runs**, ECMWF IFS | One complete model run, chosen by start time | From 14 March 2024 | **Yes, if the run is old enough** |

**The `_previous_day1` trap.** For 18:00 tomorrow it returns the value predicted at 18:00 *today*. At 09:00 today that does not exist yet. Only the first hours of the target day would be honest.

**Recommendation: Single Runs, ECMWF IFS, using the 18:00 UTC run from day D-1.** Training and live forecasting then use the same kind of run. The last target hour is about 52 hours ahead. The 00:00 UTC run of day D is fresher, but 09:00 in Budapest is 07:00 UTC in summer, which may be too early for it. If 18:00 UTC runs prove patchy, use 12:00 UTC.

Tested: a 00:00 UTC run from 1 June 2024 and a `_previous_day2` query for 1 February 2024 both returned Budapest data. The 18:00 UTC runs and archive completeness are **not tested**.

- **Limits:** 600 calls/minute, 5,000/hour, 10,000/day. No key.
- **Terms:** non-commercial use only. Data is CC BY 4.0 and needs credit.
- **Locations:** Budapest, Debrecen, Szeged, Pécs and Győr, averaged by population.
- **Backfill:** about 1,000 runs x 5 cities = 5,000 calls. We spread it out.

**Consequence:** honest weather starts in March 2024, so there are about 33 months of history. Each public holiday appears only two or three times.

### Calendar

Use the Python `holidays` package for Hungarian public holidays. Hungary also moves some working days to Saturdays. Whether the package covers these is **not checked**. If not, we keep a small CSV with its official source.

## 2. What is known at 09:00

This table decides every feature. Hours are local, on a normal 24-hour day, assuming the 1-hour publication rule holds.

| Information | Usable for tomorrow? |
|---|---|
| Demand up to the 07:00-08:00 hour today | Yes |
| Demand for the 08:00-09:00 hour today | No. It may not be published until 10:00 |
| Same hour, 1 day before the target | Only for the 8 target hours starting 00:00 to 07:00 |
| Same hour, 2 days before the target | Yes, all hours |
| Same hour, 7 days before the target | Yes, all hours |
| "Last 24 hours" average | Only if the window ends at the last published hour |
| Weather run from 18:00 UTC yesterday | Yes |
| Grid operator's day-ahead forecast | No. Benchmark only |

So the "same hour yesterday" baseline becomes: use 1 day back where published, otherwise 2 days back. The second baseline is the same hour last week.

For old data we cannot know when each value was first published. We apply a fixed assumed delay based on our own measurements, and list this as a limitation.

## 3. Evaluation periods

| Period | Dates | Use |
|---|---|---|
| Training start | From 15 March 2024 | First training window |
| Backtest | July 2025 to June 2026 | 12 monthly folds, for choosing models |
| Final test | July to December 2026 | Opened once, in Phase 4 |

The final test covers summer heat, the 25-hour day on 25 October 2026, and Christmas. The backtest covers the 23-hour day on 29 March 2026. These dates depend on the demand history check.

## 4. Architecture

```mermaid
flowchart TB
    EC["Energy-Charts API<br/>demand"]
    OM["Open-Meteo Single Runs<br/>weather forecasts"]
    CAL["Hungarian holidays"]

    subgraph GHA["GitHub Actions: temporary runners"]
        DAILY["Daily job, about 09:07 Budapest<br/>ingest, validate, forecast, score"]
        WEEKLY["Weekly job<br/>retrain, compare, promote"]
        CI["CI on each push<br/>ruff, pytest"]
    end

    subgraph STORE["Permanent storage"]
        PG[("Neon PostgreSQL<br/>data, forecasts, scores")]
        ML[("DagsHub hosted MLflow<br/>runs, model files, registry")]
    end

    API["FastAPI on Render"]
    DASH["Streamlit Community Cloud"]
    USER["Visitor"]

    EC --> DAILY
    OM --> DAILY
    CAL --> DAILY
    DAILY <--> PG
    ML -->|"live model"| DAILY
    PG --> WEEKLY
    WEEKLY <--> ML
    PG --> API
    PG --> DASH
    API --> USER
    DASH --> USER
```

### Where things persist

A GitHub runner is wiped after each job, so nothing important stays on it.

| What | Where | Free limit found |
|---|---|---|
| Data, forecasts, scores | Neon PostgreSQL | 1 GB and 100 compute-hours per project per month. Sleeps after 5 minutes |
| MLflow runs and model files | DagsHub | $0 individual plan. Its pages disagree on storage (20 GB or 200 GB). Either is enough |
| API | Render | 750 hours/month. Sleeps after 15 minutes, then takes about 1 minute to wake |
| Dashboard | Streamlit Community Cloud | Sleeps after 12 hours without traffic, according to its forum |
| Scheduled jobs | GitHub Actions | Can be delayed or dropped. Disabled after 60 days without repository activity |

Avoid Render's free PostgreSQL. It expires after 30 days.

### Design decisions

- **Batch, not live prediction.** The daily job writes 24 forecasts to PostgreSQL and the API reads them. The API does not load a model, so it is small and simple.
- **The dashboard reads PostgreSQL directly** with a read-only user. Going through the API would make visitors wait for two services to wake.
- **Simple drift checks, not Evidently.** A few SQL and pandas checks are easier to explain and enough for about ten features.
- **No Airflow, Kafka, Kubernetes or feature store.** Two scheduled jobs do not need them.
- **Late runs keep the 09:00 cutoff.** GitHub may start late, so the code filters data by cutoff rather than by "now". We store the cutoff and the real creation time.
- **Fair weekly comparison.** The challenger is trained without the last 4 weeks, then compared with the forecasts the live model really stored for those weeks. If it wins, it is refitted on all data and promoted.
- **Rollback** means pointing the live label at the previous MLflow version. DagsHub's support for MLflow aliases is to be tested in Phase 4.

## 5. Repository structure

`my-project` holds many projects. Each has its own subfolder and its own Git repository. Do not run `git init` in `my-project` itself.

```text
my-project/
└── grid-demand-forecaster/
    ├── .github/workflows/       ci.yml, daily.yml, weekly.yml
    ├── docs/                    design notes, one per phase
    ├── sql/
    │   ├── migrations/          numbered schema files
    │   └── views/               scoring and monitoring views
    ├── src/grid_demand/
    │   ├── config.py            settings from environment variables
    │   ├── timeutils.py         issue time, target hours, daylight saving
    │   ├── db.py                connections and upserts
    │   ├── ingest/              demand, weather, calendar
    │   ├── validate/            data quality checks
    │   ├── features/            point-in-time features
    │   ├── models/              baselines, linear, LightGBM, intervals
    │   ├── evaluation/          backtest and metrics
    │   ├── jobs/                daily, weekly, backfill, rollback
    │   ├── monitoring/          freshness, live error, drift
    │   └── api/                 FastAPI app and schemas
    ├── dashboard/               Streamlit app
    ├── notebooks/               exploration only
    ├── tests/                   unit, leakage, daylight saving, database
    ├── docker/                  Dockerfiles
    ├── compose.yaml
    ├── pyproject.toml
    ├── uv.lock
    ├── .pre-commit-config.yaml
    ├── .env.example
    ├── .gitignore
    └── README.md
```

We add folders when a phase needs them, not all at once.

## 6. Database schema

All timestamps are `timestamptz` in UTC and mark the start of the period.

| Table | Primary key | Other main columns |
|---|---|---|
| `demand_observation` | `source`, `ts_utc` | `interval_minutes`, `demand_mw`, `first_seen_at`, `updated_at` |
| `weather_forecast` | `model`, `run_time_utc`, `location`, `valid_time_utc` | `temperature_c`, `solar_radiation_wm2`, `wind_speed_ms`, `cloud_cover_pct`, `ingested_at` |
| `calendar_day` | `local_date` | `is_public_holiday`, `holiday_name`, `is_working_saturday` |
| `model_version` | `id` | `model_name`, `mlflow_version`, `trained_until_utc`, `backtest_mae`, `promoted_at`, `retired_at` |
| `forecast` | `issue_time_utc`, `target_ts_utc`, `model_version_id` | `yhat_mw`, `lower_80_mw`, `upper_80_mw`, `weather_run_utc`, `created_at` |
| `pipeline_run` | `id` | `job_name`, `started_at`, `finished_at`, `status`, `error_message` |
| `data_quality_issue` | `id` | `pipeline_run_id`, `check_name`, `ts_utc`, `severity`, `details` |

| View | Purpose | SQL practised |
|---|---|---|
| `v_demand_hourly` | Averages 15-minute values, only when the hour is complete | Aggregation, `HAVING` |
| `v_forecast_scored` | Joins forecasts to actuals and calculates error | Joins |
| `v_error_rolling` | 7-day and 28-day error against the baseline | Window functions |
| `v_data_freshness` | Age of the newest row per source | Aggregation |

- Upserts on the primary keys make ingestion safe to rerun.
- `first_seen_at` never changes on an upsert, so it records real publication delay from launch.
- Baselines are stored in `forecast` as ordinary models, so scoring uses one query.
- Scores live in a view, not a table. If an actual value is revised, the score updates itself.

## 7. Five biggest risks

| Risk | How we handle it |
|---|---|
| **1. Leakage** through lags, rolling features or weather | One function applies the 09:00 cutoff. Tests change all data after the cutoff and assert that features stay identical |
| **2. Demand source fails** or lacks Hungarian load | Probe before coding. Retries with backoff. `source` column. ENTSO-E token ready |
| **3. Daylight saving errors** on 23-hour and 25-hour days | UTC storage. One tested function creates target hours. Tests for 29 March and 25 October 2026 |
| **4. Late or dropped jobs** | Off-hour start minute, a second catch-up run, safe reruns, freshness alert. Weekly job commits a small metrics file so the repository stays active |
| **5. Little history**, about 33 months | Simple features, strong regularisation, holidays reported separately. We say so if the model does not beat the baseline |

## 8. Accounts and keys

| Account | Needed for | When | Secret |
|---|---|---|---|
| GitHub | Code, CI, jobs | Phase 1 | None |
| ENTSO-E | Plan B and cross-check | **Request now** | `ENTSOE_API_TOKEN` |
| Neon | PostgreSQL | Phase 5 | `DATABASE_URL` |
| DagsHub | MLflow | Phase 4 | `MLFLOW_TRACKING_URI`, username, token |
| Render | API | Phase 8 | None in code |
| Streamlit Community Cloud | Dashboard | Phase 8 | Read-only database URL |

Energy-Charts and Open-Meteo need no key. Install Docker Desktop and `uv` on the Mac before Phase 1.

## 9. Not verified

- Energy-Charts: any Hungarian response, load series id, history, publication delay
- Energy-Charts: rate limits and forecast parameter values, read from a third-party copy of its v1 specification
- ENTSO-E: the re-use list itself. Several independent sources agree that actual load is not on it, but the official document was not opened
- ENTSO-E: Hungarian history start and real publication delay
- Open-Meteo: 18:00 UTC runs, archive gaps, and when each run becomes available
- DagsHub: exact storage limit and MLflow alias support

## Sources

- Energy-Charts: <https://api.energy-charts.info/llms.txt>, specification copy <https://apis.io/apis/energy-charts-api/energy-charts-api-power-api/>
- ENTSO-E token: <https://transparencyplatform.zendesk.com/hc/en-us/articles/12845911031188>
- ENTSO-E rate limit: <https://transparencyplatform.zendesk.com/hc/en-us/articles/12783148966036-API-Rate-Limit-Part-1>
- ENTSO-E data definitions: <https://eepublicdownloads.entsoe.eu/clean-documents/mc-documents/transparency-platform/MOP/DetailedDescriptionDocument.pdf>
- ENTSO-E re-use (secondary): <https://voltstack.energy/insights/entsoe-api-guide>
- Open-Meteo: <https://open-meteo.com/en/docs/single-runs-api>, <https://open-meteo.com/en/docs/previous-runs-api>, <https://open-meteo.com/en/pricing>
- Neon: <https://neon.com/pricing>
- DagsHub: <https://dagshub.com/plans>
- Render: <https://render.com/docs/free>
- Streamlit: <https://discuss.streamlit.io/t/why-do-my-deployed-streamlit-apps-go-to-sleep-after-24-hours-and-how-can-i-prevent-it/123337>
- GitHub Actions: <https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows>
