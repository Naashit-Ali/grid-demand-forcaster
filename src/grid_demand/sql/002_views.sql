-- Hourly demand. An hour only appears when all of its 15-minute parts have arrived.
CREATE OR REPLACE VIEW v_demand_hourly AS
SELECT source,
       date_trunc('hour', ts_utc, 'UTC') AS ts_utc,
       avg(demand_mw)                    AS demand_mw
FROM demand_observation
GROUP BY source, date_trunc('hour', ts_utc, 'UTC')
HAVING sum(interval_minutes) = 60;

-- Every forecast next to what really happened. Late or revised actuals are picked up by itself.
CREATE OR REPLACE VIEW v_forecast_scored AS
SELECT f.*,
       (f.target_ts_utc AT TIME ZONE 'Europe/Budapest')::date                AS target_date,
       extract(hour FROM f.target_ts_utc AT TIME ZONE 'Europe/Budapest')::int AS local_hour,
       d.demand_mw                                                           AS actual_mw,
       abs(f.yhat_mw - d.demand_mw)                                          AS abs_error_mw,
       (d.demand_mw BETWEEN f.lower_80_mw AND f.upper_80_mw)                 AS inside_80
FROM forecast f
JOIN v_demand_hourly d ON d.ts_utc = f.target_ts_utc AND d.source = f.demand_source;

CREATE OR REPLACE VIEW v_daily_error AS
SELECT target_date,
       model_name,
       role,
       count(*)                                  AS hours_scored,
       avg(abs_error_mw)                         AS mae_mw,
       sqrt(avg(power(yhat_mw - actual_mw, 2)))  AS rmse_mw,
       avg(inside_80::int)                       AS coverage_80
FROM v_forecast_scored
GROUP BY target_date, model_name, role;

-- Seven-day moving error per model, using a window function.
CREATE OR REPLACE VIEW v_rolling_error AS
SELECT target_date,
       model_name,
       role,
       mae_mw,
       avg(mae_mw) OVER (
           PARTITION BY model_name
           ORDER BY target_date
           RANGE BETWEEN INTERVAL '6 days' PRECEDING AND CURRENT ROW
       ) AS mae_7d_mw
FROM v_daily_error;

CREATE OR REPLACE VIEW v_data_freshness AS
SELECT 'demand:' || source AS dataset, max(ts_utc) AS newest_utc FROM demand_observation GROUP BY source
UNION ALL
SELECT 'weather', max(valid_time_utc) FROM weather_forecast;
