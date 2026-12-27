"""Command line entry point: `grid <command>`."""

import argparse
import json
import logging
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import psycopg

from . import db, demo, jobs, monitoring, registry
from .config import (
    BACKTEST_END,
    BACKTEST_START,
    FINAL_TEST_START,
    HISTORY_START,
    get_settings,
)
from .evaluation import backtest, summarise, write_report
from .sources import SourceError

log = logging.getLogger("grid_demand")


def probe(_conn, _args) -> None:
    """Check the live data sources and show what they really return. Writes nothing."""
    today = datetime.now(jobs.TZ).date()
    source = get_settings().demand_source
    if source not in jobs.DEMAND_SOURCES:
        sys.exit(f"DEMAND_SOURCE={source} has nothing to download.")
    module = jobs.DEMAND_SOURCES[source]
    for label, day in (("oldest day we need", HISTORY_START), ("yesterday and today", today)):
        start = day - timedelta(days=1) if day == today else day
        rows = next(module.fetch(start, day))
        print(f"{source}, {label}: {len(rows)} rows")
        if len(rows):
            print(f"  {rows['ts_utc'].min()} to {rows['ts_utc'].max()}")
            print(
                f"  every {rows['interval_minutes'].iloc[0]} min,"
                f" {rows['demand_mw'].min():.0f} to {rows['demand_mw'].max():.0f} MW"
            )
            if day == today:
                age = datetime.now(UTC) - rows["ts_utc"].max()
                print(f"  newest value started {age.total_seconds() / 3600:.1f} hours ago")
    weather = next(jobs.open_meteo.fetch(HISTORY_START, HISTORY_START))
    print(f"open_meteo, {HISTORY_START}: {len(weather)} rows")


def _evaluate(conn, name: str, start: date, end: date, final: bool) -> None:
    settings = get_settings()
    predictions = backtest(jobs.evaluation_data(conn, final), start, end)
    print(write_report(predictions, name, settings.demand_source, settings.reports_dir))
    metrics = {
        f"{model}_{metric}": value
        for model, row in summarise(predictions).iterrows()
        for metric, value in row.dropna().items()
    }
    params = {"source": settings.demand_source, "start": str(start), "end": str(end)}
    registry.log_experiment(name, params, metrics, [f"{settings.reports_dir}/{name}.md"])


def run_backtest(conn, _args) -> None:
    _evaluate(conn, "backtest", BACKTEST_START, BACKTEST_END, final=False)


def run_final_test(conn, _args) -> None:
    path = Path(get_settings().reports_dir) / "final_test.json"
    if path.exists():
        sys.exit(f"{path} exists. The final test is opened only once.")
    yesterday = datetime.now(jobs.TZ).date() - timedelta(days=1)
    _evaluate(conn, "final_test", FINAL_TEST_START, yesterday, final=True)


def run_weekly(conn, _args) -> None:
    result = jobs.weekly(conn)
    path = Path(get_settings().reports_dir) / "weekly_history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as file:
        file.write(json.dumps(result) + "\n")


def run_demo(conn, _args) -> None:
    """Load invented data so every part can be tried without internet access."""
    if get_settings().demand_source != "synthetic":
        sys.exit("The demo needs DEMAND_SOURCE=synthetic, so it can never mix with real data.")
    today = datetime.now(jobs.TZ).date()
    weather = demo.synthetic_weather(HISTORY_START, today + timedelta(days=2))
    demand = demo.synthetic_demand(weather)
    now = datetime.now(UTC)
    db.upsert_weather(conn, weather)
    db.upsert_demand(conn, "synthetic", demand[demand["ts_utc"] < now - timedelta(hours=2)])


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its log lines would show tokens

    parser = argparse.ArgumentParser(prog="grid", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("probe", help="check the live data sources")
    commands.add_parser("migrate", help="create or update tables and views")
    add = commands.add_parser("backfill", help="load all history")
    add.add_argument("--start", type=date.fromisoformat, default=HISTORY_START)
    commands.add_parser("backtest", help="compare all models, July 2025 to June 2026")
    commands.add_parser("final-test", help="open the untouched test period, once")
    add = commands.add_parser("train", help="train the first model and make it live")
    add.add_argument("--holdout-days", type=int, default=0, help="leave out the last N days")
    add = commands.add_parser("replay", help="forecast past days the model has not seen")
    add.add_argument("--days", type=int, default=30)
    commands.add_parser("daily", help="ingest, validate and forecast tomorrow")
    commands.add_parser("weekly", help="retrain and promote only if better")
    commands.add_parser("rollback", help="go back to the previous live model")
    commands.add_parser("monitor", help="run the health checks")
    commands.add_parser("demo-data", help="load invented data")
    add = commands.add_parser("import-demand", help="load real demand from a CSV file")
    add.add_argument("path")
    args = parser.parse_args()

    today = datetime.now(jobs.TZ).date()
    actions = {
        "probe": probe,
        "migrate": lambda conn, a: None,
        "backfill": lambda conn, a: jobs.backfill(conn, a.start),
        "backtest": run_backtest,
        "final-test": run_final_test,
        "train": lambda conn, a: jobs.train_first(conn, today - timedelta(days=a.holdout_days + 1)),
        "replay": lambda conn, a: jobs.replay(conn, a.days),
        "daily": lambda conn, a: jobs.daily(conn),
        "weekly": run_weekly,
        "rollback": lambda conn, a: jobs.rollback(conn),
        "monitor": lambda conn, a: print(monitoring.run_checks(conn).to_string(index=False)),
        "demo-data": run_demo,
        "import-demand": lambda conn, a: print(jobs.import_snapshot(conn, a.path), "rows"),
    }
    try:
        if args.command == "probe":  # needs no database
            probe(None, args)
            return
        with db.connect() as conn:
            db.migrate(conn)
            actions[args.command](conn, args)
    except psycopg.OperationalError:
        sys.exit("Stopped: the database cannot be reached. Check DATABASE_URL.")
    except (SourceError, ValueError) as error:
        sys.exit(f"Stopped: {error}")


if __name__ == "__main__":
    main()
