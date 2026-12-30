# Reading Ecodan reports

## Data sources and confidence

The existing Home adapter successfully reported an Ecodan context on this installation. The generic per-measure flow, return and room calls failed there. The default consumption query returned an empty list. A blank report does not mean that heating or energy use was zero.

The new adapter reuses the authenticated GET transport in [aiomelcloudhome 0.3.4](https://github.com/erwindouna/aiomelcloudhome). The pinned package does not expose public functions for the two ATW charts. The wrapper relies on its internal request interface. Verify it after a library upgrade. The endpoint shapes are supported by [community observations of the ATW charts, sections 8 and 9](https://github.com/andrew-blake/melcloudhome/blob/main/docs/api/atw-api-reference.md#8-telemetry-sensors) and the [combined-energy analysis](https://github.com/andrew-blake/melcloudhome/blob/main/docs/decisions/027-atw-energy-from-combined-energy.md). These are independent client observations. They provide no manufacturer guarantee or evidence of live results for this installation. Offline test data never enter the live database.

| Feed | Collection | Reading the data |
| --- | --- | --- |
| Home context | About once per minute after a successful read | Power, mode, zones, DHW, optional error fields and capability flags. Unreported fields stay unavailable. Only explicitly named settings and selected model features are kept. |
| Home internaltemperatures | Hourly resolution, requested about every five minutes | System flow and return, plus tank history. Zone suffixes require explicit second-zone support. Boiler series are excluded without evidence of boiler hardware. System water does not establish fan-coil inlet temperature. |
| Home combined-energy | Daily report containing hourly buckets, fetched about every 30 minutes | The energy_consumed and energy_produced series represent interval consumption and heat output in kWh according to community evidence. The unit declared estimated energy rather than metered energy. Legacy energy rows retain their original unverified units and are excluded from these series. Current-hour values can change. Omitted hours remain unknown. |
| Classic | About once per minute | The [pymelcloud client](https://github.com/vilppuvuorinen/pymelcloud) documents LastCommunication as UTC. Some fields, especially system water, can come from slower configuration refreshes. Support at this installation depends on a working Classic registration. |

Each report query covers a single local day. First run and day changes also request the prior day. The report adapter sends UTC bounds and treats offset-free chart times as Europe/Madrid wall time for this Barcelona installation. It discards ambiguous and nonexistent local DST labels. Other unzoned Home timestamps retain their unknown offset. Measurements at the echoed end of a chart are discarded because the service can repeat the last value there. Start-of-hour points are kept, but they can represent chart interpolation. Do not treat them as independent proof that the unit recently communicated.

The adapter separately records successful polls and timestamped reports. The latter replace prior values for the same source, metric and timestamp. Error statuses contain a category or HTTP code without account information, request URLs or responses. HTTP 401, 403 and 429 suspend report collection for at least 30 minutes. Unsupported report requests back off for six hours. Other failures use increasing delays. Context polling can continue while reports are unavailable. A failed report does not erase older values.

## Optional one-time import

The normal monitoring process fetches reports automatically after launch with the new code. To fill today's and yesterday's charts without restarting an older monitor, run the following from the project directory under the same Windows account that saved the Home login.

~~~powershell
.\.venv\Scripts\python.exe telemetry.py --once
~~~

This command opens its own authenticated read-only client through Windows Credential Manager. It requires exactly one air-to-water unit and an existing archive matching the same service, email and unit. Only report rows are updated. The running dashboard keeps its connection and can display new rows on refresh. Its earlier report status messages remain in memory until it runs the updated collector. Do not schedule the one-time command on top of a current collector.

Exit 0 indicates at least one populated series. Exit 1 indicates an empty response, mismatch or request failure. Exit 2 indicates no saved login, inaccessible Windows vault or missing archive database. The command accepts no credentials on the command line.

## Verification

Run the following offline tests after changing the client or report parser.

~~~powershell
.\.venv\Scripts\python.exe -m unittest -v test_telemetry test_tracker
~~~

For a live comparison, check matching timestamps against the controller and vendor charts. Confirm flow, return, energy units, local time and the sensor locations before interpreting a cold-air event. A healthy context response alone does not establish that either report works.
