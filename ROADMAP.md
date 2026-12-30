# Delivery and verification

| Phase | Implemented | Remaining evidence |
| --- | --- | --- |
| 1 · Windows | Fixed port 18793, virtual environment, local sign-in and optional Credential Manager recovery. Live Home context verified. LAN and sign-in startup are opt-in. | Reboot and LAN phone checks pending. Classic registration unverified. |
| 2 · Cloud | Home and Classic adapters, timestamp safeguards, ATW water and combined energy report reader. Home water chart verified separately. | Check automatic report retrieval in a desktop session, controller generation, device cadence and Classic coverage. See [capabilities](CAPABILITIES.md). |
| 3 · History | SQLite polls, reports, markers, 400-day default retention, CSV, persistent classified events and incremental refresh. | Compare classifications with controller indications during real events. See [event definitions](EVENT_MODEL.md). |
| 4 · Dashboard | Theme selection, time windows, chart inspection, incident timeline, confidence, daily comparison and statistics. | Missing fields remain blank. Detailed server analysis requires the updated Python process. |
| 5 · Optimisation | [Controller and API comparison](OPTIMISATION.md), DHW candidate statistics and conditional advice. | Gather complete reheats and incident evidence before any recommendation to change a setting. |
| 6 · Thermostat | Optional local status adapter, explicit datapoint mapping, passive observations and inlet probe input. | Pending replacement hardware, valve and fan tests, motor board and wiring verification. See [setup](THERMOSTAT.md). |
| 7 · Prevention | Simulation, delays, hysteresis, recovery, override, emergency disable and decision history. | Calibrate with independent inlet evidence. No physical control exists. |

Keep automatic control disabled. Protect freeze prevention, disinfection and hydraulic circulation. Any future actuator implementation needs separate explicit approval.
