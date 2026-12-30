# Optional local Xiaomi temperature and humidity reader

This Windows 11 helper is separate from the gateway import. Choose just one source for each physical position. The direct reader is off by default. It requires the PC's Bluetooth adapter, an explicitly selected sensor address, an active tracker and a standard readable Bluetooth profile.

## Compatibility

Xiaomi Spain lists Bluetooth Low Energy and a measurement range of 0–60 °C and 0–99% RH for the [Monitor 2, LYWSD03MMC](https://www.mi.com/es/product/mi-temperature-and-humidity-monitor-2/specs/), [Monitor 3, MJWSD05MMC](https://www.mi.com/es/product/xiaomi-smart-temperature-and-humidity-monitor-3/specs/) and [Monitor Clock, LYWSD02MMC](https://www.mi.com/es/product/xiaomi-temperature-and-humidity-monitor-clock/specs/). These specifications do not confirm a standard readable Environmental Sensing service on any particular model or firmware. Direct use is conditional. No physical unit has been verified with this code.

The reader checks the configured address and requires an exact match from the Device Information service's Model Number String (180A/2A24). It then requires a single Environmental Sensing service (181A) with readable Temperature (2A6E) and Humidity (2A6F). It decodes the [Bluetooth SIG characteristic definitions](https://www.bluetooth.com/specifications/gss/) and drops malformed, unknown or out-of-range values. A humidity reading of 100% is legal in the SIG format but outside this model list's stated range. The timestamp is the PC's UTC read time. The sensor may measure less often.

If the profile is unavailable, choose the [Xiaomi Bluetooth gateway](https://www.mi.com/global/support/article/KA-06856/) and its authorized integration instead. This helper never tries a private characteristic, decodes manufacturer advertisements, changes firmware or asks for a vendor key. No equipment automation consumes these room readings.

## Local setup

Keep the existing dashboard running on port 18793. The helper requires three recent matching Home polls and rejects ambiguous feeds. Save a local configuration at `%LOCALAPPDATA%\EcodanMonitor\xiaomi-ble.json` outside the repository. Use only addresses already known to belong to the sensors you selected. Replace the placeholders below or remove a position entirely.

~~~json
{
  "ceiling": {"model":"LYWSD03MMC", "address":"<ceiling Bluetooth address>"},
  "floor": {"model":"LYWSD03MMC", "address":"<floor Bluetooth address>"}
}
~~~

Use six pairs of hexadecimal digits separated by colons. Each sensor needs a different address. The reader does not store or print addresses. The [Bleak client](https://bleak.readthedocs.io/en/stable/api/client.html) can perform an implicit nearby lookup to resolve the requested address. The helper does not enumerate targets, collect other advertisements, request pairing, subscribe to notifications or perform characteristic writes. It requests uncached reads and checks each sensor sequentially.

From the project directory, install the optional dependency and test one read.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ble.txt
.\.venv\Scripts\python.exe xiaomi_ble.py --once
~~~

For ongoing observation, run the following command and keep that terminal open. Stop with Ctrl+C.

~~~powershell
.\.venv\Scripts\python.exe xiaomi_ble.py --watch --interval 300
~~~

The minimum interval is 60 seconds. Temporary errors back off to an hour. Unsupported profiles stop for that run. Home source changes stop the worker. The separate report series are xiaomi_ceiling_temperature, xiaomi_floor_temperature, xiaomi_ceiling_humidity and xiaomi_floor_humidity. Only complete validated temperature and humidity pairs are submitted to history. These air measurements cannot establish water temperature or fan operation.

For offline validation, run `.\.venv\Scripts\python.exe -m unittest -v test_xiaomi_ble`. The tests use fakes without a Bluetooth adapter or external connections.
