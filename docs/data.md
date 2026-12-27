# The real demand data

| Used for | Source |
|---|---|
| `./start.sh real` and the results in the README | Downloaded from MAVIR |
| `./start.sh public` and the online version | Downloaded from Energy-Charts, CC BY 4.0 |
| `./start.sh offline` | The saved file described below |

Energy-Charts publishes later than MAVIR: about 3 hours against 15 minutes when checked on 27 December 2026. The
project therefore assumes a 4-hour delay for it, in training and in live use.

`data/hungary_demand.csv`: 104,085 readings of Hungary's net system load, every 15 minutes, from
1 January 2024 to 25 December 2026. It stays on your computer: `.gitignore` keeps `data/` out of Git.

| Period | Origin | Copied from |
|---|---|---|
| January 2024 to 19 October 2026 | ENTSO-E Transparency Platform, actual total load | [albertopag/temperature_electrical_load_europe](https://github.com/albertopag/temperature_electrical_load_europe) |
| 25 October to 25 December 2026 | MAVIR, net actual load, operational | [georgesmichael1/hun-energy-intelligence](https://github.com/georgesmichael1/hun-energy-intelligence) |

## Can these copies be trusted?

They are third-party copies, so they were checked against other sources:

| Check | Result |
|---|---|
| All 8,784 hours of 2024 against ENTSO-E's separately published Power Statistics | Average difference 0.14 MW |
| MAVIR against a stored Energy-Charts response, one day, 96 values | Average difference 6.8 MW, about 0.1% |
| MAVIR part against an original MAVIR Excel file, two days, 192 values | Average difference 0.02 MW |

## Problems found and how they are handled

| Problem | Handling |
|---|---|
| One impossible reading, 8,266 MW between two values near 5,750 (17 October 2024) | Dropped by the new spike check |
| Two readings about 1,300 MW too low (8 February 2025) | Dropped by the same check |
| 137 hours missing, 19 to 24 October 2026 | Left missing |
| One reading missing at each year end | That hour is left out |

## Terms

ENTSO-E's actual load is reported not to be on its free re-use list, and MAVIR's re-use terms were not
found. Studying the data is different from republishing it. Settle this before showing actual demand on
a public website, or use Energy-Charts (CC BY 4.0) for the public version.
