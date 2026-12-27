-- All timestamps are UTC and mark the start of the period they describe.

CREATE TABLE IF NOT EXISTS demand_observation (
    source           text             NOT NULL,
    ts_utc           timestamptz      NOT NULL,
    interval_minutes smallint         NOT NULL CHECK (interval_minutes IN (15, 30, 60)),
    demand_mw        double precision NOT NULL,
    first_seen_at    timestamptz      NOT NULL DEFAULT now(),
    updated_at       timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (source, ts_utc)
);

CREATE TABLE IF NOT EXISTS weather_forecast (
    location            text             NOT NULL,
    valid_time_utc      timestamptz      NOT NULL,
    lead_hours          smallint         NOT NULL DEFAULT 48,
    temperature_c       double precision,
    solar_radiation_wm2 double precision,
    wind_speed_kmh      double precision,
    cloud_cover_pct     double precision,
    ingested_at         timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (location, valid_time_utc)
);

CREATE TABLE IF NOT EXISTS model_version (
    version        text             PRIMARY KEY,
    recipe         text             NOT NULL,
    trained_until  date             NOT NULL,
    comparison_mae double precision,
    created_at     timestamptz      NOT NULL DEFAULT now(),
    promoted_at    timestamptz,
    retired_at     timestamptz
);

-- The model itself, a few hundred kilobytes. Kept here because GitHub's runners are wiped after
-- every job and the free services used online have no other permanent file storage.
CREATE TABLE IF NOT EXISTS model_file (
    version    text        PRIMARY KEY,
    content    bytea       NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- One row per model per target hour. Rows are never changed after they are written.
CREATE TABLE IF NOT EXISTS forecast (
    target_ts_utc  timestamptz      NOT NULL,
    model_name     text             NOT NULL,
    issue_time_utc timestamptz      NOT NULL,
    role           text             NOT NULL CHECK (role IN ('model', 'baseline')),
    mode           text             NOT NULL CHECK (mode IN ('live', 'replay')),
    model_version  text,
    demand_source  text             NOT NULL,
    yhat_mw        double precision NOT NULL,
    lower_80_mw    double precision,
    upper_80_mw    double precision,
    created_at     timestamptz      NOT NULL DEFAULT now(),
    PRIMARY KEY (target_ts_utc, model_name)
);

CREATE TABLE IF NOT EXISTS pipeline_run (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_name    text        NOT NULL,
    started_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status      text        NOT NULL DEFAULT 'running',
    message     text
);

CREATE TABLE IF NOT EXISTS data_quality_issue (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    check_name text        NOT NULL,
    ts_utc     timestamptz NOT NULL,
    details    text        NOT NULL,
    found_at   timestamptz NOT NULL DEFAULT now(),
    UNIQUE (check_name, ts_utc)
);

CREATE TABLE IF NOT EXISTS monitoring_check (
    checked_at timestamptz      NOT NULL DEFAULT now(),
    check_name text             NOT NULL,
    value      double precision,
    threshold  double precision NOT NULL,
    status     text             NOT NULL CHECK (status IN ('ok', 'warning', 'no data')),
    PRIMARY KEY (checked_at, check_name)
);
