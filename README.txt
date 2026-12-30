ECODAN MONITOR    /    WINDOWS TROUBLESHOOTING

Run Home.cmd from the extracted project directory. Both Home.cmd and Start.cmd use the same fixed port. The local dashboard
is http://127.0.0.1:18793/ and accepts logins only through that loopback host.
If the port is occupied, check for an existing tracker before running another.
The earlier migration dashboard on 18792 and original feed on 18791 belong
to the first deployment. Do not depend on either for a new installation.

Credential Manager unavailable
Run Home.cmd in a normal Windows desktop under the user who saved the login.
Windows can deny access to isolated shells. Browser login without saving is
also supported. Open the Home or Classic link to retry after an auth error.
Use the service where your Ecodan is already registered. Additional login
challenges or account limits may prevent third-party clients from connecting.

No measurements
Inspect the status, latest poll, device time and API coverage separately.
No device timestamp means freshness cannot be verified. Avoid inferring
compressor, fan, valve or protection states from a blank reading. The Home
telemetry report can take several minutes to populate. ATW chart times use Madrid local time when unzoned.
Ambiguous times are discarded. See TELEMETRY.md for report diagnostics.

History
The new tracker uses private-data/tracker.sqlite. A stored feed resumes when
the same account and unit reconnect. The original deployment can be mirrored
with tracker.py --bridge only while its single trusted local Home process
is on 18791. This optional migration feed is isolated from native collection.
Do not reuse the bridge for another account. It reads the last 24 hours only.

Legacy console
Run monitor.py directly for the legacy console on 18789. Choose 1 Demo, 2 Classic, 3 Home or 4 Both.
The legacy app stores separate 30-day histories in %LOCALAPPDATA%\EcodanMonitor.
It does not use saved credentials. CSV is in the PC time zone. The separate
preview.py exposes simulated data on all interfaces on 3000.

Clients
https://github.com/vilppuvuorinen/pymelcloud
https://github.com/erwindouna/aiomelcloudhome

Upgrades and event history
A second Home.cmd leaves the current session running. HTML updates on reload.
Python changes take effect after the next normal stop and launch. To refresh
the event archive separately, run .venv\Scripts\python.exe event_worker.py --once
from the project directory. Use --rebuild to recompute after a manual repair.
Do not start a second collector on another port. If the thermostat observation
is stale, the study abstains. See THERMOSTAT.md for local disable and override.
