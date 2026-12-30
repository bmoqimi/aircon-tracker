# Resuming MELCloud Home history

The importer uses the same pinned client and read-only report transport as the collector. No additional service or browser session is required. Historical data enter the reports table. They never create context polls, health checks, incident markers or equipment commands.

## Running on Windows

A previously successful native Home poll and a Windows Credential Manager entry for EcodanTracker/Home are required. The CLI starts its own read-only session under the Windows account that saved the login. It checks for exactly one air-to-water unit and matches the account and unit to an existing tracker archive. Start in the project directory.

~~~powershell
.\.venv\Scripts\python.exe backfill.py
~~~

For a short run, use the following command.

~~~powershell
.\.venv\Scripts\python.exe backfill.py --days 7 --steps 8
~~~

The CLI asks the error-history adapter to refresh once at startup. The bounded step count applies to historical report windows. Avoid repeatedly starting multiple importers. Ctrl+C stops the importer. Completed windows remain in SQLite. A cancelled request becomes eligible again when its 90-second lease expires.

Each step claims at most one date and one kind of report. The default horizon is 400 calendar dates including today, or fewer if ECODAN_DAYS sets a shorter retention. This is a local request limit, not a promise of 400 days of vendor history. Earlier results can be empty, sparse, truncated or withheld. At least 30 seconds separate historical attempts across processes sharing the same archive. The pinned library may retry transient errors within a call. A full horizon can take many hours. The CLI and scheduled worker share checkpoints, so one worker is normally sufficient.

## Imported evidence

| Report | Stored metrics | Interpretation |
| --- | --- | --- |
| Internal temperatures | flow_temperature, return_temperature, tank_water_temperature, set_tank_water_temperature, reported zone water series | Hourly report mode preserves individual chart times. The Zone 1 suffix is independent from system flow and return. A single-zone suffix consisting only of 25 Â°C is withheld as a possible placeholder. |
| Comfort graph | room_temperature, room_target, outdoor_temperature, optional Zone 2 | Vendor zone readings. A room setpoint may be inactive in flow-control mode. These readings do not establish fan-coil inlet or discharge temperature. |
| Combined energy | energy_consumed, energy_produced | Hourly kWh by community interpretation. The controller identified estimated energy capability. Absent intervals remain missing. |
| Operating history | mode_hot_water, mode_space_heating, mode_cooling, mode_idle, mode_freeze_protection, mode_legionella | Named transitions only. The value 1 marks a transition, without any duration or numeric mode interpretation. Numeric, unknown or mismatched unit records are excluded. ATW availability remains unverified. |

Zone 2 series require an explicit second-zone flag. The importer suppresses the artificial chart-end echo. Other points may contain chart interpolation, especially tank setpoints. Context readings remain the primary source for current targets. Calendar windows use Europe/Madrid for chart timestamps and handle daylight saving transitions. A time with no explicit offset that falls in a skipped or repeated local hour is dropped.

Operating history uses a different response format. The community example has no timezone. The importer preserves unzoned mode labels for CSV export with no epoch for analysis. Only after verifying those times against independent evidence, set ECODAN_MODE_TIMEZONE to UTC or Europe/Madrid before import. This setting does not reinterpret existing rows or clear prior checkpoints. Use the same setting throughout a deployment. Transition timestamps with explicit offsets can be used without configuration. Do not infer a complete heating timeline across missing transitions.

## Checkpoints

The backfill_days table has one row per source, day and report kind. Its status distinguishes reported points, empty windows, current-day partial results and failures. The points column counts accepted values in the last response, not incremental inserts. Replaying a successful window replaces measurements at matching source, metric and timestamp. The backfill_gate table coordinates concurrent workers. Both are local only.

Dates are visited newest first. Current-day partial windows refresh hourly and are revisited after midnight. Both of the most recent completed dates are checked every six hours to pick up delayed publications, including changes to previously populated days. Older empty windows are checked weekly. Older populated windows remain checkpointed. Every fourth attempt prioritizes the oldest due retry if fresh work is waiting. Unexpected formats and unsupported requests suspend the affected family for 24 hours. Transient errors back off from five minutes to six hours. Authentication or rate-limit responses pause the source for at least 30 minutes. The report_pauses table shares these deadlines between the importer and the live report worker, including across relaunches. Context polling has its own schedule. The CLI can exit early during an extended pause. The retained checkpoints allow future runs to continue. Exit 0 means the configured batch finished, 1 indicates an error or extended pause, and 2 means prerequisites are missing.

## Sources and tests

The [independent ATW reference](https://github.com/andrew-blake/melcloudhome/blob/main/docs/api/atw-api-reference.md#8-telemetry-sensors) describes the water, comfort and energy reports. The [operating-history response](https://github.com/andrew-blake/melcloudhome/blob/main/docs/api/melcloudhome-telemetry-endpoints.md#2-operation-mode-history--reference-only) is a community reference, not a manufacturer guarantee for a particular model. See [TELEMETRY.md](TELEMETRY.md) for client assumptions.

~~~powershell
.\.venv\Scripts\python.exe -m unittest -v test_backfill test_telemetry
~~~

The tests use synthetic report fixtures and temporary databases. Coverage includes day selection, account isolation, unit matching, mode mapping, timezone handling, clock changes, interruption recovery, rate limiting, idempotent scheduling and the absence of fabricated polls.

## Fault history and existing sessions

The updated Home collector checks the [ATW error log](https://github.com/andrew-blake/melcloudhome/blob/main/docs/api/atw-api-reference.md#10-error-log) hourly through the same authenticated client. It retains offset-aware timestamps, short alphanumeric codes and separate clearance times. It excludes free-text reasons. A blank fault report, a failed request and a current context without an active fault convey different information. An empty table does not prove a fault never occurred.

The dashboard lists temperature, energy, weather, mode and fault coverage for the selected range. Orange lines mark fault times. The desktop collector automatically resumes historical windows on normal startup. Backfill.cmd runs just the private archive importer with the saved Windows login. An older process can stay connected while archive_watch.py updates weather and events, then the helper retires when it sees the new server. Run at most one helper. The helper does not sign in.

See [weather sources](WEATHER.md) and [incident matching](EVENT_MODEL.md). Close reports of a heating interruption and a fault are evidence of timing only.
