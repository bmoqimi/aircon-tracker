# Ecodan heating monitor

Run a local, read-only Mitsubishi Ecodan tracker on Windows. Use the incident button when a fan coil starts blowing cold air. Compare the timestamp with reported operating periods and temperature history. No Home Assistant, equipment control or third-party dashboard is required.

The optional [BECA draught protection](THERMOSTAT.md#draught-protection) is disabled by default. After a supervised test, it can temporarily lower and restore the target. It never commands thermostat power.

## One portal

Open [the portal](http://127.0.0.1:18793/) on this PC. Overview, Xiaomi, Smart Life and Health share one web process on port 18793. The Health tab shows the last watchdog check. LAN devices can view readings and export history. Account setup and health details stay on this PC.

For an existing multi-port installation run **UpgradePortal.cmd** once from the project folder under the Windows account that runs the tracker. It checks backups and sessions before switching. Keep the existing private-data directory and startup registration.

## Windows background operation

After preparing the virtual environment, double-click **InstallBackground.cmd** once from the project folder under your normal Windows account. The installer uses a limited, interactive Task Scheduler task called **Aircon Tracker Health**. It starts immediately and at sign-in. A recurring trigger relaunches the monitor if it exits. If Task Scheduler is unavailable the installer tries a per-user Startup shortcut instead. Both use pythonw.exe and check every 30 minutes without a visible console. The PC must be awake and the user signed in.

The background launcher enables a read-only HTTP dashboard on the PC's single private IPv4 address on port 18793 for peers in its /24. Only use this on a trusted network. Another device on that subnet can view readings and export history without a password. With multiple private interfaces, set ECODAN_LAN to the desired local IPv4 before launch. The monitor never changes Windows Firewall. Local loopback remains available for setup and marking.

See private-data/health.json for the latest results and private-data/background.log for rotating logs. A missing portal restarts on the next check. Stale data, blocked ports and expired logins are reported without killing active sessions. MELCloud can restore its saved Windows login. The [Xiaomi](http://127.0.0.1:18793/xiaomi/) and [Smart Life](http://127.0.0.1:18793/smartlife/) readers are included when you run Home.cmd. Select **Remember this connection** during account approval to restore them after a restart. Disconnect removes that reader's local session. An expired or revoked session needs fresh approval. To disable automatic start, stop and delete the named task in Task Scheduler or remove the matching shortcut from shell:startup, then sign out.

## Local database and recovery

The main SQLite database in **private-data/tracker.sqlite** stores Mitsubishi polls, reports, events, incident markers, Barcelona weather, Xiaomi samples and any verified Smart Life readings. Each source retains its own timestamps. An offline reader cannot supply measurements. Missing samples stay missing. The default rolling history is 400 days. Earlier observation and optional local thermostat databases are also checked when present.

Background checks run at launch and at the hour and half-hour. Each performs a SQLite quick check and creates one daily backup per database under **private-data/backups**. New snapshots include committed WAL changes and pass a full integrity check before publication. The 14 most recent daily snapshots are retained on the same disk. For protection against disk loss, copy completed snapshots to another drive. Never copy a live database by itself or overwrite a running database. To recover, stop the services, preserve the current database and its WAL and SHM sidecars together, and restore an intact snapshot to a clean database location before relaunching.

Run the following inside the project to verify storage and create today's snapshots if missing.

~~~powershell
.\.venv\Scripts\python.exe db_maintenance.py
Get-Content .\private-data\health.json
~~~

Windows protects opt-in reader sessions for the current Windows user. They stay under private-data/sessions, separate from measurements, database backups and source control.

## Manual start

1. Install 64-bit Python 3.12 or newer with Python on PATH. Clone this repo or extract the source ZIP into a writable folder.
2. Double-click **Home.cmd** or **Start.cmd**. Both use the fixed dashboard port 18793. If the tracker is already running, the launcher leaves it in place. It prepares the virtual environment and starts the tracker. The watchdog and portal run without a console. This also enables the LAN view described above.
3. Open [the dashboard](http://127.0.0.1:18793/). Use [MELCloud Home](http://127.0.0.1:18793/login/Home) or [Classic](http://127.0.0.1:18793/login/Classic) for the account where the heat pump is registered. Each service expects exactly one air-to-water unit. No equipment is paired or migrated.
4. Optional Windows Credential Manager storage lets Home.cmd reconnect on later launches. The form saves only after a successful read. To save directly from PowerShell under your normal Windows user, run these lines in the project directory. Substitute your account email. Leave the password out of the command.

~~~powershell
cmdkey.exe /generic:EcodanTracker/Home /user:you@example.com /pass
if ($LASTEXITCODE -eq 0) { .\Home.cmd }
~~~

Use EcodanTracker/Classic for the other service. Saving an entry replaces the previous entry for that service. Manage entries in Windows Credential Manager under Windows Credentials. Restart the tracker after changing a stored login. The running process holds its login in memory. An unchecked box does not delete a previously stored entry.

## What to look for

Select the correct feed and click **Cold air now** locally when the symptom begins. Record the FTC icons and compare the nearby mode, tank and water readings. A hot water period with a rising tank is consistent with hot water priority. An explicit defrost report is stronger evidence than a temperature dip. A missing value cannot rule out defrost. System flow does not establish fan-coil inlet temperature.

The top row shows the latest poll and its age. The chart, operating periods and CSV follow the selected time range. Use Madrid as the PC time zone for custom date boundaries. A gap over 105 seconds splits periods. Spans are elapsed poll times, not verified controller run times. Home interval energy is labelled in kWh and may be estimated. A blank chart means no usable series. Raw DefrostMode numbers are not classified as defrost.

## Bedroom sensors

Use [Xiaomi setup](XIAOMI.md) to sign in locally, select two Bluetooth monitors and record the time they were placed. The heating dashboard stays on port 18793. Select Xiaomi in the local portal for setup. It never writes to the sensors.

## Historical data

The Home collector requests [Mitsubishi reports and fault history](BACKFILL.md) and stores [hourly Barcelona weather](WEATHER.md). Automatic review candidates appear separately from **Cold air now** markers. See [the evidence model](EVENT_MODEL.md) for time windows and confidence limits. Report availability and date coverage depend on the account and equipment.

## Installation options

Local only by default. To share read-only measurements and CSV on a trusted private network, set ECODAN_LAN to the PC's own private IPv4 address before launching Home.cmd. Open the corresponding IP on port 18793. Sign-in and incident marking remain local. Anyone with network access can read the exposed history over unencrypted HTTP. Do not forward the port.

For optional automatic start at Windows sign-in, save a verified login and place a shortcut to Home.cmd in the current user's shell:startup folder. Remove the shortcut to disable. The PC must stay awake. This is a desktop application, not a Windows service.

## Architecture and data

- tracker.py serves the local dashboard, sign-in forms, incident timestamps, JSON and CSV. vault.py reads optional per-user Windows credentials.
- collector.py uses pymelcloud and aiomelcloudhome. monitor.py supplies the common adapters. Default context polling is 60 seconds after each completed read, with backoff up to 30 minutes. The [ATW report reader](TELEMETRY.md) requests water about every five minutes and energy about every 30 minutes. Initial collection includes the previous Madrid day.
- history.py stores service/account/unit-separated polls, reported series and markers in private-data/tracker.sqlite. Default retention is 400 days. Set ECODAN_DAYS to customize it. Reports deduplicate by metric and source timestamp. Repeated context polls are retained as observations, even if the device has not advanced. Avoid committing or sharing the data directory.
- [Event analysis](EVENT_MODEL.md) classifies retained evidence in events.py. The tracker refreshes the derived SQLite archive every five minutes. The dashboard requests a fresh analysis of the selected range. A running older server can show the new page with basic client-side periods until the next normal launch.
- [Settings evaluation](OPTIMISATION.md) describes how to interpret the 30-minute, 60-minute and 10-degree comparisons. They are never applied.
- [Thermostat and inlet study](THERMOSTAT.md) covers the optional local observation worker and simulation. The worker has no device write operation. The dashboard shows its status only on loopback. See [capabilities](CAPABILITIES.md) and [roadmap](ROADMAP.md).
- Running monitor.py directly starts the older console application on 18789, including the separately labeled demonstration. Its storage and export rules differ. See [troubleshooting](README.txt).

## Development checks

~~~powershell
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe check.py
.\.venv\Scripts\python.exe -m unittest -v
~~~

Optional dashboard smoke test with Node.js 20 or newer: `node test_dashboard.cjs`.

Tests use local fixtures and temporary databases. Do not paste credentials, raw account responses or personal identifiers in bug reports.
