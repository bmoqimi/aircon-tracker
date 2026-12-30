# Ecodan capability register

This register intentionally omits identifiers, raw payloads and private readings.

## Observed through the original MELCloud Home adapter

| Evidence | Status |
| --- | --- |
| Operation mode | Idle observed. The installed model maps Stop to idle. |
| Tank and target, Zone 1 and outdoor temperature | Numeric readings present. Some readings changed across polls. Zone 1 sensor location unverified. |
| Flow and return, DefrostMode, device communication time | Blank on the observed context adapter. Does not establish that these are unavailable from separate reports. |
| Update interval | About 60 seconds between successful local polls. Device cadence unknown. Unchanged values can be cached or stable. |
| Classic comparison | Requires a registered unit and successful Classic login. |

## Direct Home collector observation

The first native poll after Windows credential setup included a room target, zone heating strategy, forced hot water flag, power and error state. The unit declared estimated energy consumption and production, with measured capability flags false. The first flow, return and room history requests returned client connection errors. The energy query returned no values. These results do not prove the device lacks those measurements.

## Client capabilities requiring live validation

The signed-in Home water report displayed time-stamped tank, target, flow, return and outdoor readings. A small subset of Hour tooltips was transcribed directly into the matching private archive, with Madrid offsets converted to UTC. The values were not sampled at a common fixed cadence. Some changes were two minutes apart. The chart can repeat or interpolate endpoints. This cannot establish sensor freshness. The Day chart can aggregate values and was excluded.

The Home energy screen labels daily consumption and production as estimated kWh. The two dates reviewed did not establish usable hourly readings. Missing buckets remain missing. The updated collector uses separate ATW water and energy requests through the pinned client. Offline tests verify parsing, timing and deduplication. Live retrieval through this new path still needs verification under the desktop Windows account. See [report details](TELEMETRY.md).

The Home model defines zone setpoints, forced hot water, standby, operating modes, fault state and meter capability flags. The collector checks a limited set of optional fields including pump, valve, compressor, target flow, energy, humidity, controller and firmware. Field names beyond the model are hypotheses. Missing keys remain unknown. Controller generation and outdoor model have not been identified.

The Classic client 2.11.0 maps a named defrost status. Its flow/return fields can come from slower configuration updates. A client-reported mode is not independent confirmation at the controller. No DefrostMode number alone is accepted as evidence.

## Settings and controller evidence

The Home ATWUnitControl model offers zone mode and setpoint, heat/cool flow setpoints, tank setpoint, forced hot water, power and standby fields. Classic exposes zone operation and temperature setters. None has been called or verified as writable on the installed unit. No control routes exist in this application.

Mitsubishi's [FTC4 data book, controller menus](https://library.mitsubishielectric.co.uk/pdf/download_full/875#page=35) and [DHW sequence](https://library.mitsubishielectric.co.uk/pdf/download_full/875#page=39) describe hot-water priority and timing restrictions for that generation. Confirm the installed generation before using its documentation. Normal/Eco, tank temperature drop, run and restriction limits, schedule timers, weather compensation curve and legionella schedules need model-specific verification. A selectable heating curve mode does not imply access to the curve itself. Defrost settings are unverified.

No settings changes are recommended from idle readings. First compare several marked incidents against DHW, controller-confirmed defrost and measured water recovery. Evaluate the proposed timing or temperature changes only after confirming the FTC model, available controls and baseline performance.


See [settings and evaluation protocol](OPTIMISATION.md) for the full comparison.
