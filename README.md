# ⚡ Hungary electricity demand forecaster

**Every morning at 09:00, this system forecasts how much electricity Hungary will use in each hour of the
next day. Then it checks how wrong it was.**

[![CI](https://github.com/Naashit-Ali/grid-demand-forcaster/actions/workflows/ci.yml/badge.svg)](https://github.com/Naashit-Ali/grid-demand-forcaster/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![MLflow](https://img.shields.io/badge/MLflow-model%20registry-0194E2?logo=mlflow&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![Streamlit](https://img.shields.io/badge/Streamlit-dashboard-FF4B4B?logo=streamlit&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)

### 👉 [Open the live demo](https://grid-demand-forcaster-hu.streamlit.app/)

[![Dashboard](docs/dashboard.png)](https://grid-demand-forcaster-hu.streamlit.app/)

The free server sleeps when nobody visits, so the first load can take a minute.

## Results on real data

A 12-month backtest, July 2025 to June 2026. The model is retrained each month and only ever forecasts days it
has not seen.

| Method | Average error | In % | 80% interval coverage |
|---|---|---|---|
| Most recent same hour | 436 MW | 9.1% | - |
| Same hour last week | 406 MW | 8.4% | - |
| LightGBM | 173 MW | 3.5% | 81% |
| **Ridge regression (live model)** | **149 MW** | **3.1%** | **81%** |

**63% less error than the best simple rule.** Weather forecasts made the biggest difference:

![Error by hour of day](docs/error-by-hour.svg)

- **The simpler model won.** Ridge beat LightGBM both with and without weather.
- **Weather cut the error by 34%**, from 227 to 149 MW. At noon it fell from 465 to 280 MW.
- **Not yet done:** the final test on July to December 2026 has been run only without weather (4.9% error).
- **Recent weeks were harder.** In the 28 days to 27 December 2026 the live demo's error was 207 MW, and its 80%
  interval held the real value only 67% of the time.

Full tables: [with weather](reports/backtest.md), [without weather](reports/without-weather/backtest.md),
[final test without weather](reports/without-weather/final_test.md).

## What makes it more than a notebook

- **No peeking at the future.** A forecast uses only what was public at 09:00. Tests corrupt all later data and
  check that no feature changes.
- **Real weather forecasts, not measured weather.** Tomorrow's weather is unknown today, so the backtest uses
  archived forecasts too.
- **Handles days with 23 and 25 hours** when the clocks change.
- **Retrains weekly and promotes carefully.** A new model goes live only if it cuts the error by at least 2%.
  One command rolls back.
- **Watches itself:** data freshness, live error against the baseline, interval coverage and drift.

## How it works

```mermaid
flowchart LR
    DEM["Electricity demand<br/>MAVIR or Energy-Charts"] --> DAILY
    OM["Weather forecasts<br/>Open-Meteo, 5 cities"] --> DAILY
    HOL["Hungarian holidays"] --> DAILY
    DAILY["Daily job<br/>collect, check, forecast"] <--> PG[("PostgreSQL")]
    PG <--> WEEKLY["Weekly job<br/>retrain and compare"]
    WEEKLY <--> ML[("MLflow<br/>model versions")]
    ML -- "live model" --> DAILY
    PG --> API["FastAPI"]
    PG --> DASH["Streamlit dashboard"]
```

## Run it yourself

You only need [Docker Desktop](https://www.docker.com/products/docker-desktop/).

```bash
./start.sh public  # real data from Energy-Charts and Open-Meteo, from download to dashboard
./start.sh real    # the same with demand from MAVIR, used for the results above
./start.sh demo    # invented data, works without the data providers
```

Dashboard: <http://localhost:8501>. API: <http://localhost:8000/docs>.

| Command | What it does |
|---|---|
| `./start.sh run daily` | Update data and forecast tomorrow |
| `./start.sh run weekly` | Train a challenger and promote it only if it is better |
| `./start.sh run rollback` | Return to the previous live model |
| `./start.sh run final-test` | Open the untouched test period, once |
| `./start.sh stop` | Stop everything and keep the data |

## Project structure

```text
grid-demand-forecaster/
├── src/grid_demand/
│   ├── sources/          one file per data provider
│   ├── sql/              tables, views and a window function
│   ├── config.py         all settings
│   ├── timeutils.py      the 09:00 cutoff and clock changes
│   ├── validate.py       duplicates, gaps, spikes, late data
│   ├── features.py       what the model may know
│   ├── models.py         baselines, ridge, LightGBM, 80% intervals
│   ├── evaluation.py     rolling-origin backtest and reports
│   ├── registry.py       model versions in MLflow
│   ├── jobs.py           backfill, daily, weekly, rollback
│   ├── monitoring.py     health and drift checks
│   ├── api.py            FastAPI: /health /forecast /metrics /model-info
│   └── cli.py            the `grid` command
├── dashboard/app.py      Streamlit dashboard
├── tests/                54 tests: leakage, clock changes, data sources, full pipeline
├── reports/              measured results
├── docs/                 design, data checks, deployment
├── .github/workflows/    tests, daily forecast, weekly retraining
├── compose.yaml          database, API and dashboard in Docker
└── start.sh              one entry point
```

## Design decisions

| Decision | Reason |
|---|---|
| Only data public at 09:00 is used | Anything later would not exist in real use. Tests corrupt later data and check that nothing changes |
| Weather forecasts made 48 hours ahead, not observed weather | Observed weather would make the backtest look better than reality |
| Forecasts are stored and never overwritten | The error shown is the error that was really made |
| Scores are a SQL view | Corrected demand values update the scores without a job |
| A new model must cut error by 2% | Prevents switching models because of luck |
| Batch forecasts, not a model inside the API | 24 numbers a day do not need live prediction |
| Simple drift checks instead of Evidently | Five checks are easier to understand and explain |

## Limitations

- Weather history starts in 2024, so each holiday was seen only two or three times.
- For old data the publication time is unknown. A 1-hour delay is assumed. In 101 snapshots from
  November and December 2026, MAVIR was never more than 15 minutes behind.
- Backtests use final demand values. In the same snapshots, later corrections were negligible.
- Weather is a population-weighted average of five cities.
- No public hourly demand data was found for single cities such as Debrecen.
- The backtest retrains monthly, while the live system compares models weekly.
- Intervals assume that recent errors look like future errors.

More: [how it works and interview notes](docs/how-it-works.md), [going online](docs/deploy.md),
[original design](docs/phase-0-design.md).

## Data credits

- Demand, public version: [Energy-Charts](https://www.energy-charts.info), CC BY 4.0
- Demand, results above: [MAVIR](https://www.mavir.hu). The data itself is not part of this repository
- Weather: [Open-Meteo](https://open-meteo.com), CC BY 4.0. Hourly values are averaged across cities
