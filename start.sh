#!/usr/bin/env bash
# One entry point for running the project on your own computer.
set -euo pipefail
cd "$(dirname "$0")"

usage() {
  cat <<'TEXT'
./start.sh demo         try everything with invented data (about 5 minutes)
./start.sh offline      real demand from data/hungary_demand.csv, without weather
./start.sh check        ask the real data sources what they return
./start.sh real         load real data, compare models, forecast, open the dashboard
./start.sh public       like real, but with Energy-Charts data, which may be shown publicly
./start.sh online       fill the online database named in .env.online
./start.sh run <cmd>    run one job on the real data: daily, weekly, rollback, final-test ...
./start.sh stop         stop everything (your data is kept)
TEXT
}

job() { docker compose run --rm jobs "$@"; }

# The same job, but writing to the online database and the online MLflow.
online() {
  docker compose run --rm --no-deps -e DATABASE_URL -e MLFLOW_TRACKING_URI \
    -e MLFLOW_TRACKING_USERNAME -e MLFLOW_TRACKING_PASSWORD -e MLFLOW_ARTIFACT_ROOT= jobs "$@"
}

use_demo() {
  export COMPOSE_PROJECT_NAME=grid-demo DEMAND_SOURCE=synthetic REPORTS_FOLDER=reports/demo
}

use_offline() {
  export COMPOSE_PROJECT_NAME=grid-offline DEMAND_SOURCE=snapshot USE_WEATHER=false
  export REPORTS_FOLDER=reports/without-weather
}

use_public() {
  export COMPOSE_PROJECT_NAME=grid-public DEMAND_SOURCE=energy_charts
  export REPORTS_FOLDER=reports/energy-charts
}

use_real() { export COMPOSE_PROJECT_NAME=grid-real; }

stop_all() {
  COMPOSE_PROJECT_NAME=grid-demo docker compose --profile tools down
  COMPOSE_PROJECT_NAME=grid-offline docker compose --profile tools down
  COMPOSE_PROJECT_NAME=grid-public docker compose --profile tools down
  COMPOSE_PROJECT_NAME=grid-real docker compose --profile tools down
}

forecast_and_open() {
  echo "== Training a model that has not seen the last month, to replay that month fairly"
  job train --holdout-days 32
  job replay --days 31
  echo "== Training the live model on all data"
  job train
  echo "== Forecasting tomorrow"
  job daily || echo "Tomorrow's forecast was not made (see the message above). Try later: ./start.sh run daily"
  docker compose up -d api dashboard
  echo
  echo "Dashboard: http://localhost:8501"
  echo "API docs:  http://localhost:8000/docs"
}

if ! docker info >/dev/null 2>&1; then
  echo "Docker is not running. Install and open Docker Desktop, then try again."
  exit 1
fi

case "${1:-}" in
  demo)
    stop_all
    use_demo
    docker compose build
    job demo-data
    job backtest
    forecast_and_open
    ;;
  offline)
    if [ ! -f data/hungary_demand.csv ]; then
      echo "data/hungary_demand.csv is missing. Use ./start.sh real instead."
      exit 1
    fi
    stop_all
    use_offline
    docker compose build
    job import-demand data/hungary_demand.csv
    job backtest
    forecast_and_open
    ;;
  check)
    use_real
    docker compose build
    job probe
    ;;
  real | public)
    stop_all
    "use_$1"
    docker compose build
    job probe
    echo "== Loading history from February 2024"
    job backfill
    echo "== Comparing models. Results go to ${REPORTS_FOLDER:-reports}/backtest.md"
    job backtest
    forecast_and_open
    ;;
  online)
    if [ ! -f .env.online ]; then
      echo "Create .env.online first. See step 4 in docs/deploy.md."
      exit 1
    fi
    set -a
    . ./.env.online
    set +a
    for name in DATABASE_URL MLFLOW_TRACKING_URI MLFLOW_TRACKING_USERNAME MLFLOW_TRACKING_PASSWORD; do
      if [ -z "${!name:-}" ]; then
        echo "$name is empty in .env.online"
        exit 1
      fi
    done
    use_public
    docker compose build
    online backfill
    online train --holdout-days 32
    online replay --days 31
    online train
    online daily || echo "Tomorrow's forecast was not made (see the message above). GitHub will do it."
    echo "The online database is ready."
    ;;
  run)
    shift
    use_real
    job "$@"
    ;;
  stop) stop_all ;;
  *) usage ;;
esac
