# Xiaomi Home bedroom sensors

## Connect the gateway

1. Start Home.cmd and wait for three fresh MELCloud Home polls. Run Xiaomi.cmd on the same PC. It installs the optional pinned community [mijiaAPI](https://github.com/Do1e/mijia-api) dependency on first use. Leave the helper running.
2. Open [local sensor setup](http://127.0.0.1:18794/). Select the account region used in Xiaomi Home. Europe is the initial suggestion for Spain. Confirm your app region before signing in. The helper also offers Mainland China.
3. Choose **Show Xiaomi sign-in QR**. Use the Xiaomi Home app scanner and confirm the intended sign-in. This is a community integration, with no official guarantee for a particular model or region. Xiaomi may grant the local client wider account access than sensor history. Do not send anyone the code or credentials. The reader disables plaintext session storage. Select **Remember this connection** to save the approved service session and selected pair with Windows protection. Disconnect removes the saved session. Without this option, sign in again after restart. Expired sessions need renewed approval.
4. Choose two distinct Bluetooth thermometers. Check the names and models before starting. The suggested pair is **ceiling** for the outlet and **floor** for the floor-level reference. The separate unit named **sensor bedroom** is not automatically selected. An app room name does not verify physical location. Check both thermometers side by side before moving them to identify a persistent offset.
5. Choose **Collect readings**. When the monitors are actually in place, confirm placement from that moment. Pause comparison before moving them again. Avoid obstructing the air outlet. Leave the floor-level reference out of the direct air stream. Earlier values remain sensor history without a verified position. The archive pins the selected pair with a local fingerprint to avoid silently mixing devices after sign-in.
6. On the [heating dashboard](http://127.0.0.1:18793/) select bedroom temperatures, humidity or outlet minus floor. Positive means warmer at the outlet. The live comparison needs both readings within 120 seconds of each other and no more than 600 seconds old. An approximate comparison can use temperatures up to 10 minutes apart when both are no more than 20 minutes old. Approximate comparisons are labelled separately and excluded from strict diagnostics. A temperature difference does not prove that the fan is running. A ceiling-to-floor gradient can occur even with the fan off. No threshold controls equipment.

## Coverage and limits

Europe requests the `xiaomiio` service for `de.api.io.mi.com`. Mainland China uses the library's `mijia` service. A successful phone approval can still leave device discovery returning code 2 when the service does not match. Retrying discovery alone cannot change the approved service.

The optional automatic recording checkbox matches only a single **ceiling** and a single **floor** by name, ignoring case and surrounding spaces. Duplicate or missing names require manual selection. Automatic recording keeps the existing placement status for the same saved device assignment. A first connection starts unconfirmed.

[Xiaomi gateway help](https://www.mi.com/global/support/article/KA-06856/) explains how to check the Bluetooth gateway connection. Verify history in the mobile app with phone Bluetooth off. That establishes cloud visibility in the app only. Compatibility with the external client is a separate check.

This connector filters discovered devices to Bluetooth sensor_ht models. Only after explicit selection does it request temperature property 4100 and humidity property 4102 through the community user-device-data interface. It accepts scalar readings, one-element arrays and four-character MiBeacon hex strings (little-endian tenths) with Unix seconds or milliseconds. The isolated xiaomi_values.py decoder receives measurement values only and can be updated while the authenticated helper stays running. Unsupported payloads and measurements outside the validated ranges are excluded. Verify displayed values and times against the mobile app before interpreting them. No session IDs, local keys or raw device responses are written to the project.

Live queries run about every two minutes per property, with at least five seconds between requests. The gateway may report less often. Historical requests work backwards in pages of 50 samples to the first empty page or local retention limit. Relaunching re-reads pages and skips identical records. A blank series can mean no available history or an unsupported sensor. Do not run multiple sources for the same pair simultaneously. The upgraded collector and event worker attach eligible paired readings to marked incidents and automatic review candidates.

The setup page listens on loopback only. Closing the page leaves collection running. An older dashboard process may not see a placement marker before its requested data window. The updated tracker reads the last marker before the window after normal startup. If credentials expire, use **Disconnect** and reconnect.

## File and Bluetooth alternatives

To import a timestamped export, prepare a CSV with time,placement,temperature,humidity. Time must include a UTC offset or Z. Placement is ceiling or floor. Temperature is Celsius and humidity is percent. A single-sensor file without a placement column can use --placement floor or --placement ceiling. Conflicts are rejected and missing values stay missing.

~~~powershell
.\.venv\Scripts\python.exe bedroom.py --csv readings.csv --check
.\.venv\Scripts\python.exe bedroom.py --csv readings.csv
~~~

An optional [direct BLE reader](BLE.md) requires verified, readable standard characteristics. No direct compatibility was assumed for Xiaomi Bluetooth monitors. A CSV import or direct BLE reading alone does not confirm placement.
