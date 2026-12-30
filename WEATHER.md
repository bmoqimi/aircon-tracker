# Barcelona weather context

Weather comes from [Open-Meteo](https://open-meteo.com/) under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The program converts published hourly data to UTC timestamps, filters invalid values and stores local copies. The free API is for [non-commercial use](https://open-meteo.com/en/terms). This integration uses public city-centre coordinates, 41.39 N and 2.17 E. It never requests geolocation. Open-Meteo receives the coordinates, requested variables, dates and normal web connection information. No MELCloud readings, credentials or equipment identifiers are sent.

## Interpretation

These are city-scale model estimates. They do not measure humidity or frost at the outdoor coil. A difference between the city estimate and the Mitsubishi outdoor sensor is expected. Use weather to compare conditions surrounding interruptions. Even cold and humid conditions alone cannot confirm a defrost cycle.

| Local report field | Meaning | Unit |
| --- | --- | --- |
| weather_temperature | Air at 2 m | °C |
| weather_humidity | Relative humidity at 2 m | % |
| weather_dew_point | Dew point at 2 m | °C |
| weather_precipitation | Total over the preceding hour ending at the timestamp | mm |
| weather_wind | Wind speed at 10 m | km/h |

The [historical API](https://open-meteo.com/en/docs/historical-weather-api) supplies older days. The [forecast API](https://open-meteo.com/en/docs) supplies recent model estimates from the preceding seven UTC days through the current hour while archive data matures. Future hours are excluded. As each day ages out of the recent window, the archive replaces its estimates wherever valid values exist. A failed request never erases previous readings. No hourly points are interpolated. The data are stored separately from heat-pump polls and never create operating events by themselves.

## Collection and troubleshooting

Refreshes follow the clock hour. The dashboard draws each model value as a step for up to one hour, with its source time in the tooltip. Gaps stay open. During a delayed update the summary can show the preceding hour with a warning. The chart and CSV do not add measurements for a missing hour.

Call `await weather.refresh(history, source)` hourly for an authenticated source. Collection covers the smaller of 400 days and ECODAN_DAYS. Each source uses its own SQLite weather_cache day checkpoints. Complete blocks are skipped on repeat runs. Missing fields are retried on the next refresh. HTTP 429 pauses further requests for the pass. Temporary network or server failures receive two retries after two and four seconds. The collector uses Python's standard HTTPS client with certificate verification.

To update the already running local Home feed once, run this from the project directory in PowerShell.

~~~powershell
.\.venv\Scripts\python.exe weather.py --once
~~~

The command requires the last three active Home polls from the preceding ten minutes to match exactly one local archive. It sends no credentials and never restarts the monitor. The JSON summary gives the number of submitted rows, gaps in returned series, error categories, status and distinct stored weather hours. A partial result exits with code 1. The dashboard CSV includes all five report fields. Dates use UTC in storage and Madrid time in the dashboard. Run `python -m unittest test_weather` for offline checks.
