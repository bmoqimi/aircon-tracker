# aircon-tracker

A read-only Mitsubishi Ecodan monitor for Windows. Compare hot-water cycles and possible defrost events with the times your fan coil blows cold air. Works with MELCloud, MELCloud Home, or both, without Home Assistant.

## Run on Windows

1. Install [Python 3.12 or newer](https://www.python.org/downloads/windows/) with the Python launcher.
2. Clone this repository or extract the [source ZIP](https://github.com/bmoqimi/aircon-tracker/archive/refs/heads/main.zip).
3. Double-click `Start.cmd`. It creates a local virtual environment and installs the dependencies.
4. Choose **Demo** for simulated readings or select the service where your Ecodan is registered. Enter credentials only in the local console.
5. Open [the dashboard](http://127.0.0.1:8787). Keep the console running while monitoring.

LAN sharing is optional. Only enable it on a trusted private network. Anyone who can reach the dashboard can read and export the history over unencrypted HTTP. Never forward port 8787 to the internet.

## Reading the results

The dashboard charts tank, flow and return temperatures over 1, 6 or 24 hours. CSV export includes up to 30 days of local history. Cloud samples may be delayed or incomplete. Verify possible defrost with the FTC controller. Freeze protection is a separate state.

See the [setup and troubleshooting guide](README.txt) for network settings, storage and limitations. The monitor expects one air-to-water unit per service and Celsius readings.

## Development

With a Python 3.12+ virtual environment active, run:

```sh
python -m pip install -r requirements.txt
python check.py
python monitor.py
```

The offline checks exercise both adapters and the dashboard with simulated data. The optional `preview.py` serves simulated data only on all interfaces on port 3000.
