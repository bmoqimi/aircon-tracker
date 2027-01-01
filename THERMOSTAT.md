# Fan-coil observations and simulation

## Smart Life cloud reader

Start Home.cmd, then open [Smart Life setup](http://127.0.0.1:18793/smartlife/). The [Tuya account linking flow](https://www.home-assistant.io/integrations/tuya/) uses the public Home Assistant registration and Tuya Device Sharing SDK. Approval may be labelled Home Assistant and cover more than this tracker reads. Review it in the app. Enter the Smart Life User Code locally, scan with Smart Life, and choose **Check approval**. This works independently of the LAN worker below. No Smart Life password or local key is requested.

Select **Remember this connection** to save the approved account link and selected device with Windows protection for this user. Otherwise the link lives in memory until restart. Closing a tab is fine. Expired or revoked access requires relinking. Disconnect clears local state. Use Smart Life to revoke sharing. Discovery lists thermostat candidates, including offline units when the account exposes them. It can return an empty list. After pairing the replacement in Smart Life, stop any previous recording, refresh devices and explicitly choose the new bedroom fan-coil thermostat. Check the reported temperature, target, power, mode and fan setting against the app. Unknown fields stay blank.

Every two minutes the worker reads the selected unit and timestamps the cloud poll in the local Home archive. This is the time the tracker checked Smart Life. An online flag cannot establish when a device measured a temperature. Offline polls omit cached settings. A local fingerprint records changes of the bedroom fan-coil device. Recording by itself sends no commands.

## Draught protection

Use [local Smart Life setup](http://127.0.0.1:18793/smartlife/) on the tracker PC. LAN access remains read-only. The tracker sends only Celsius target changes. It never commands power on or off.

1. Ask the installer to verify BAC-3000ALW compatibility and [fan control 00](https://manualspro.net/534105-beca-bac-3000-series-wifi-thermostat-user-guide). Setting 01 can keep the fan running. Verify manual heating, fixed speed and a target above room temperature (20 C minimum room, 30 C maximum target).
2. Stay present for **Test a two-minute pause**. The target drops to two degrees below the rounded-down room reading, with a 19 C minimum. Confirm that the fan stops, the target returns automatically and the fan resumes. The thermostat stays powered and can call for heat at the lower target.
3. **Arm once** permits one pause in eight hours. A changed target, fan, mode, power or device cancels recovery. A manual off stays off. Check the target when turning it back on. Stopping recording or disconnecting cancels recovery. Closing the tab does not. Enable Remember for recovery across restarts.

The provisional rule runs on two-minute polls. After arming and placement verification it requires two falling heater readings 5-15 minutes apart, both below 28 C and less than 4 C above their respective further readings. Each pair must be within five minutes and the latest pair within 15 minutes. Further must be 19-30 C. Heat pump polls must show uninterrupted idle or hot water for at least ten minutes covering both pairs, without errors or gaps over 105 seconds. Missing evidence suppresses the action. These thresholds have no calibrated probability. Fixed speed and heat demand cannot establish airflow.

Recovery checks every 30 seconds. A fresh heater sample during sustained heating at least 29 C and 5 C above further permits early restoration. The estimate uses the 80th percentile time to the first 29 C sample during continuous heating, from cold starts below 28 C in the last seven days. It needs eight successful observations and at least 80% success. A recent contradictory cold sample blocks predictive recovery. These are sample times, not precise airflow measurements. The original target is also requested if the room nears the temporary target, or after 25 minutes regardless of heat pump data. Connectivity loss, a sleeping PC or device failure can delay recovery past 30 minutes. Retry while the target and settings still match, abandoning stale requests after eight hours. An observed manual change takes precedence. Changes between polls may be missed.

Local API under /smartlife/ uses GET status and form POST test-pause, arm and disarm. The first two require the current protection.nonce and confirm=BAC-3000ALW, plus matching loopback Host and Origin. No client-supplied device ID or command is accepted. Verify writable [temp_set](https://developer.tuya.com/en/docs/iot/f?id=K9gf45ld5l0t9) against status metadata and check readback. SQLite beca_pauses saves a pending target before sending, and beca_actions records outcomes. Only a pending restoration survives process restart. No automatic rearming.

### Room planning

room_schedule.py evaluates optional weekly Celsius targets per room in Madrid time. Room schedules do not control equipment. A target carries over until the next change, including overnight. Stale and missing measurements suppress the comparison. A future room policy should use a representative occupied-zone sensor, keeping outlet temperature for airflow diagnostics. Compare proposed targets against observed comfort, heating interruptions and equipment cycling before considering control. A fan setting alone cannot confirm airflow.

## Local thermostat worker
The optional worker records signals from one known local thermostat and a separately timestamped pipe thermometer. It cannot change equipment. It supplies no actuator, no Tuya write path and no automatic start. The model BAC-3000ALW, the individual thermostat's datapoints, the BLDC motor interface, valve behaviour and independent fan operation still require hardware verification. No hardware evidence can be inferred from the automated fixtures.

## First use

Run the following commands in PowerShell from the project directory, after installing the main tracker. Only a thermostat requires the optional package.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-tuya.txt
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\EcodanMonitor" | Out-Null
~~~

Place a JSON object in **%LOCALAPPDATA%\EcodanMonitor\thermostat.json**. Keep device identifiers and secrets out of the file. The worker refuses unknown top-level configuration keys. Start with the pipe-only example below. It runs without a Tuya connection and abstains from fan decisions.

~~~json
{
  "service": "Home",
  "pipe": true,
  "independent": false,
  "interval": 60,
  "stale": 105,
  "low": 28,
  "high": 32,
  "delay": 120,
  "restore_delay": 120
}
~~~

Set service to Home or Classic, matching the registered feed on port 18793. Times are seconds and temperatures are Celsius. A separate local sensor logger must replace **inlet.json** in the same folder atomically at each measurement. Each object requires a numeric celsius and the actual observation time, including UTC offset. The example below is a schema illustration, not a reading to reuse.

~~~json
{"celsius": 29.4, "observed_at": "2026-01-01T10:00:00+01:00"}
~~~

Use a verified fan-coil inlet measurement. Neither tank nor system flow is a substitute. Keep pipe set to false for thermostat-only logging. Restart the optional worker after a configuration change.

## Local thermostat

After registering the unit in the manufacturer's supported app, confirm that local status is supported and obtain its device ID, local key, assigned LAN address and protocol version through your authorized account. The tracker performs no device scans, enrollment, key retrieval or guesses. Do not supply a Wi-Fi password or cloud password. To store the device-specific local key, replace YOUR_DEVICE_ID with the Tuya ID and type the local key at the hidden Windows prompt.

~~~powershell
cmdkey.exe /generic:EcodanTracker/Tuya /user:YOUR_DEVICE_ID /pass
~~~

Add address (a private IPv4 string), version (the confirmed numeric Tuya protocol version) and fields (initially an empty object) to the configuration. The worker uses one explicit address and TinyTuya's [Device.status read API](https://github.com/jasonacox/tinytuya/blob/master/API.md). It never connects to arbitrary discovered devices. If a local read fails, verify the registered identity, IP address, version and whether another client is holding the device connection. A failed local read does not prove the equipment is offline.

~~~powershell
.\.venv\Scripts\python.exe thermostat.py inspect
~~~

Inspect lists returned datapoint IDs, value types and explicitly mapped values. It suppresses raw responses and identifiers. Match each datapoint against the specific product schema, the physical display and observed changes. Unknown or absent values remain null. Each field entry needs a unique dp, the confirmed decimal ID as a string. Configure only verified fields.

| fields key | Meaning and conversion |
| --- | --- |
| power | Direct boolean, or an explicit map to JSON booleans |
| thermostat_mode | Explicit map to heating, cooling, ventilation or auto |
| room, target | Raw numeric datapoint divided by a confirmed divisor of 1, 2, 10 or 100 |
| fan | Explicit map to low, medium, high, auto or off |
| valve | Direct boolean or map. Record whether the schema describes demand or feedback |
| fan_inhibited | Separate optional boolean or map for reported inhibition |

For example, the shape of one field specification is `{"dp":"ID","map":{"DEVICE_HEAT_VALUE":"heating"}}`. Replace both placeholders after observing the actual device. A map's keys are strings. For boolean inputs use lowercase true and false as keys. Do not copy fixture IDs. A thermostat mode alone does not demonstrate that the fan can stop independently.

## Monitoring

Keep the main tracker running. From a separate PowerShell window run one read or start recurring observations.

~~~powershell
.\.venv\Scripts\python.exe thermostat.py once
.\.venv\Scripts\python.exe thermostat.py watch
~~~

The worker reads only the selected service at 127.0.0.1:18793. It records local poll time, plant mode and timestamp, normalized thermostat observations, inlet value and timestamp, diagnostic state, and simulation decisions in **private-data/thermostat.sqlite**. Polls and policy changes follow the main ECODAN_DAYS retention setting. Stop with Ctrl+C. Use one worker per installation. The local database is separate from Home and Classic histories.

~~~powershell
.\.venv\Scripts\python.exe thermostat.py show
.\.venv\Scripts\python.exe thermostat.py evidence
~~~

Evidence counts the last 5,000 samples, including observed power-down transitions within the freshness window, coincident changes in the valve signal, and reported fan-off or inhibition while the valve signal is on. A demand bit is not proof of actual water circulation. A shared timestamp cannot establish causation or independent writability. Review these signals against physical observations and the verified interface documentation before considering any future control. The worker never switches off the thermostat to test it.

## Simulation only

The simulator defaults to disabled. The emergency disable and manual override flags persist in SQLite. They take effect in the latest view immediately and invalidate any pending transitions before the next worker decision. Run these commands in a second window as needed. None sends an equipment command.

| Command after thermostat.py | Effect |
| --- | --- |
| disable | Emergency stop of simulation. Read-only monitoring continues |
| override | Suspend decisions for manual operation |
| resume | Clear manual override. Does not enable a disabled simulation |
| enable | Enable hypothetical decisions only. Does not clear manual override |

The independent flag must remain false until the installed hardware's fan-only behaviour has been verified. A hypothetical inhibition needs confirmed heating mode, an identified running fan setting, independent operation, fresh equipment, cloud and inlet observations, and a sustained inlet below the low threshold. A DHW or defrost indication alone never suffices. Restoration requires space-heating mode and a sustained inlet above the high threshold. The study remembers the previous setting and records it in the hypothetical restore decision. It does not write that setting. Changes in fan setting, stale or missing readings, clock reversal, gaps, manual override, a cloud outage, cooling and protected modes cancel pending decisions. Duplicate sensor observations do not advance the timers. The proposed 28 and 32 degree thresholds and 120-second delays are uncalibrated. They imply no recommendation for this installation.

Raw tracker CSV can also be replayed offline. To study a properly joined recording supply extra columns inlet, inlet_time (ISO timestamp with offset), fan, heating=1 and independent=1, and optionally override=1. Ordinary exports will abstain when these signals are absent.

~~~powershell
.\.venv\Scripts\python.exe simulation.py .\recording.csv --simulate --low 28 --high 32 --delay 120 --restore-delay 120 --stale 105
.\.venv\Scripts\python.exe -m unittest -v test_thermostat test_simulation
~~~
