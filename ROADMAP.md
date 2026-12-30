# Development roadmap

## Available

- Windows bootstrap, read-only local web UI, original Home feed migration, optional saved credentials and opt-in LAN viewing.
- SQLite poll and report history, CSV, incident markers, time windows, daily comparisons and observed operating periods.
- Separate Home history requests and Classic adapter. See CAPABILITIES.md for observed versus unverified fields.
- Offline simulation study with no actuator integration. Run simulation.py against exported CSV. It emits JSON lines and defaults to disabled. The --simulate flag enables hypothetical decisions only. Additional columns required are inlet, inlet_time with UTC offset, fan, heating=1 and independent=1. Use override=1 to suppress decisions. Normal cloud exports lack verified inlet and fan information, so the study abstains. The provisional 28/32 °C and 120-second parameters are for replay only.

## Next evidence

1. Verify native reports, units and timestamps, Classic registration, actual freshness and controller identification. Test Windows sign-in recovery on the deployment PC.
2. Compare cold-air markers with trusted controller evidence. Add persistent classified episodes, uncertainty, time to recovery, availability and cycling statistics when their signals are reliable. Expand coverage for humidity and produced heat if available.
3. Identify the replacement thermostat and supported Tuya datapoints after installation. Verify the motor interface, valve behavior and independent fan inhibition before considering equipment control. Evaluate a timestamped inlet probe.
4. Calibrate on recorded events. Keep simulation separate from physical controls. No equipment changes without explicit approval. Preserve protective functions and hydraulic circulation.
