# Comparing heating interruptions

## What the evidence supports

Only idle operation was present during the initial Home validation. The water report establishes system flow and return, not the temperature entering the fan coil. No recorded incident establishes a cause yet. Keep the current configuration as the baseline. Do not infer demand from the zone sensor until its position is known.

| Setting | Evidence in the clients | Physical verification |
| --- | --- | --- |
| DHW Normal or Eco | No verified selector | Check FTC mode. Normal uses full output. Eco can take longer and may reduce energy use depending on conditions. |
| Tank target | Read on Home, setpoint in Home control model | Confirm cylinder target and applicable limits |
| DHW temperature drop | No verified client field | FTC start differential and sensor location |
| Maximum operation | No verified client field | FTC time limit and whether a cycle actually reaches it |
| DHW restriction | No verified client field | Check behavior after a time-limited run. It is not necessarily a lockout after every cycle. |
| Weekly DHW schedule | Schedule navigation visible in Home. No verified write | Check controller timer, holidays and priority exceptions |
| Weather compensation | Zone strategy observed, curve editing unknown | Verify curve endpoints and zone sensor assignment on FTC |
| Heating water target | Home control model contains flow setpoints. Current target unverified | Check active control strategy. A room setpoint may have no effect on a fixed-flow loop. |
| Legionella prevention | Named operating mode in client, scheduling unverified | Preserve the protective cycle and schedule |
| Defrost | Classic named state, no verified Home confirmation or adjustment | Observe controller indication and water recovery. Preserve flow and protections. |

Model support is not permission or proof of a writable field. No setter has been tried.

## Evaluation protocol

1. Collect comparable days including normal DHW use, cold weather and at least several marked symptoms. Note controller mode at the marker. Check heat demand, independent pipe temperature and verified fan and valve signals when available.
2. Compare duration of complete DHW runs, interruptions and time back to heating. A 30-minute cap is relevant only where long runs coincide with symptoms. Check for incomplete reheats and additional starts. A 60-minute restriction warrants review only with repeated demand after a capped run.
3. Compare the observed tank target minus starting tank reading against 10 °C. Sampling delay, stratification, scheduling and forced runs can distort this proxy. A larger differential might reduce starts at the expense of available hot water.
4. If considering Normal versus Eco, compare similar outdoor conditions and draw patterns. Track energy per comparable day, DHW recovery, comfort complaints and the time the inlet remains cold. Missing energy prevents efficiency conclusions. No automatic changes are made.
5. For symptoms without a DHW transition, check controller-confirmed defrost, protection periods, compressor starts, demand ending and valve/fan timing. An observed mode transition cannot establish a hydraulic fault.

## Manufacturer references

- [Mitsubishi controller manual, hot water](https://library.mitsubishielectric.co.uk/pdf/download_full/4951#page=7)
- [FTC4 controller menu and DHW parameters](https://library.mitsubishielectric.co.uk/pdf/download_full/875#page=35)
- [DHW operating sequence and restriction example](https://library.mitsubishielectric.co.uk/pdf/download_full/5314#page=46)

These are examples from Mitsubishi documentation. The installed FTC generation and outdoor model remain unknown. All thresholds and comparisons above are engineering hypotheses.
