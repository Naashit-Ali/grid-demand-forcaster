# How it works, in plain language

## The story of one day

1. At 09:07 the daily job downloads the newest demand and weather forecasts.
2. It removes impossible values and writes down anything missing.
3. For each of tomorrow's hours it builds one row of clues, called **features**.
4. The live model turns each row into a forecast with a low and a high value.
5. Two simple rules, the **baselines**, make forecasts too, for comparison.
6. Everything is saved. When the real demand arrives, SQL calculates the errors.

## Where to look in the code

| Read in this order | What you learn |
|---|---|
| `src/grid_demand/timeutils.py` | Target hours, the 09:00 cutoff, clock changes |
| `src/grid_demand/features.py` | What the model may know |
| `tests/test_leakage.py` | The proof that it knows nothing more |
| `src/grid_demand/models.py` | Baselines, both models, intervals |
| `src/grid_demand/evaluation.py` | The backtest |
| `src/grid_demand/jobs.py` | Daily job, weekly comparison, rollback |
| `src/grid_demand/sql/` | Tables, upserts, views, window function |

## Words to know

- **MAE:** average size of the error, in MW.
- **RMSE:** like MAE, but large errors count more.
- **MASE:** MAE divided by the usual error of "same as last week". Below 1 is better than that rule.
- **Coverage:** how often the real value was inside the interval. For an 80% interval it should be near 80%.
- **Upsert:** insert a row, or update it if it exists. This makes reruns safe.
- **Drift:** the data now looks different from the data before.

## Interview questions

**Why not use observed weather in the backtest?**
It is not known the day before. The backtest would measure a system that cannot exist.

**It is Monday 09:00 and you forecast Tuesday 15:00. What demand can you use?**
Everything up to Monday's 07:00-08:00 hour. Monday 15:00 has not happened, so the latest
same-hour value is from Sunday.

**Why not `_previous_day1` from Open-Meteo?**
For Tuesday 15:00 it was predicted on Monday 15:00, six hours after our cutoff.

**Why rolling-origin instead of a random split?**
A random split trains on days after the test days. Real forecasting never can.

**How do you handle clock changes?**
Storage is UTC. One function lists the real hours of a local day: 23, 24 or 25. Lags use the same
wall-clock hour, because people live by the clock.

**How are the intervals made?**
Cut the past year into six blocks. Forecast each block with a model trained only on earlier days, and
take the 10th and 90th percentile of the errors for each hour. The first version used only the last
8 weeks. On real data its band held the truth 76% of the time instead of 80%, because errors change
with the seasons.

**Why did ridge beat LightGBM?**
Demand follows its own recent past almost in a straight line, there are only about 2.5 years of data,
and trees cannot predict beyond values they have seen. It won with weather (149 against 173 MW)
and without (227 against 256 MW).

**Why not retrain every day?**
It was measured on a full year of real data (ridge, without weather). Retraining daily gave an average error of
224.7 MW, weekly 225.1, monthly 226.6 and once a year 228.7. One more day hardly changes what a model learned from
about a thousand days. New data still helps every day, because the features always use the latest demand.

**How is the weekly comparison fair?**
The challenger does not train on the last 28 days. The live model's forecasts were stored before
those days happened. Both are scored on the same hours.

**What could still be wrong?**
See the limitations in the README. Naming them yourself is a strength in an interview.
