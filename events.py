"""Read-only, poll-based heating event inference. No device controls."""

from bisect import bisect_left, bisect_right
from datetime import datetime, timedelta, time
from itertools import groupby
import json
import math
import re
import statistics
from zoneinfo import ZoneInfo

from history import epoch

TZ = ZoneInfo("Europe/Madrid")
GAP = 105
WINDOW = 600
WEATHER_AGE = 3600
LOW_FLOW = 28.0
WEATHER = {
    "weather_temperature": ("temperature", -90, 65),
    "weather_humidity": ("humidity", 0, 100),
    "weather_dew_point": ("dew_point", -100, 65),
    "weather_precipitation": ("precipitation", 0, 1000),
    "weather_wind": ("wind", 0, 500),
}
HEAT = "Space heating"
DHW = "Hot water"
PAUSE = "Heating interruption"
RECOVERY = "Heating recovery"
CONFIRMED = "Confirmed defrost"
REPORTED = "Defrost reported"
POSSIBLE = "Possible defrost"
MODES = {
    HEAT,
    DHW,
    REPORTED,
    POSSIBLE,
    "Freeze protection",
    "Legionella",
    "Idle",
    "Cooling",
    "Standby",
}
MODE_REPORTS = {
    "mode_hot_water": DHW,
    "mode_space_heating": HEAT,
    "mode_cooling": "Cooling",
    "mode_idle": "Idle",
    "mode_freeze_protection": "Freeze protection",
    "mode_legionella": "Legionella",
}
TEMPS = ("tank", "target", "room", "outdoor", "flow", "return_water", "inlet")
METRICS = {
    "flow_temperature": "flow",
    "return_temperature": "return_water",
    "room_temperature": "room",
    "tank_water_temperature": "tank",
    "set_tank_water_temperature": "target",
    "outdoor_temperature": "outdoor",
    "room_target": "room_target",
}


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _mean(values):
    nums = [v for v in values if _num(v)]
    return round(statistics.fmean(nums), 2) if nums else None


def _sample(row):
    if row is None:
        return None
    return {"t": row["t"], "mode": row["mode"], **{k: row[k] for k in TEMPS if _num(row.get(k))}}


def _prepare(rows, points):
    """Keep distinct fresh device times and retain unstamped polls as observations."""
    values = {}
    for p in points:
        key = METRICS.get(p.get("metric"))
        if key and _num(p.get("t")) and _num(p.get("value")) and -60 <= p["value"] <= 110:
            values.setdefault(key, {})[p["t"]] = p["value"]
    times = {key: sorted(series) for key, series in values.items()}
    counters = dict(polls=len(rows), stale=0, repeated=0, unstamped=0, report_matches=0)
    clean = []
    last_stamp = None
    for t, raw in sorted({r["t"]: r for r in rows}.items()):
        stamp = epoch(raw.get("device_time"))
        if stamp is None:
            counters["unstamped"] += 1
        elif not -30 <= t - stamp <= GAP:
            counters["stale"] += 1
            continue
        elif last_stamp is not None and stamp <= last_stamp:
            counters["repeated"] += 1
            continue
        else:
            last_stamp = stamp
        mode = raw.get("mode")
        row = dict(t=t, mode=mode if mode in MODES else "Unknown", stamped=stamp is not None)
        for key in (*TEMPS, "humidity", "hz", "compressor", "error", "error_code"):
            if key in raw:
                row[key] = raw[key]
        if raw.get("defrost_confirmed") is True:
            row["mode"] = CONFIRMED
        for key, axis in times.items():
            pos = bisect_right(axis, t) - 1
            if pos >= 0 and t - axis[pos] <= 45 and not _num(row.get(key)):
                row[key] = values[key][axis[pos]]
                row.setdefault("from_report", set()).add(key)
                counters["report_matches"] += 1
        clean.append(row)
    counters["usable"] = len(clean)
    counters["gaps"] = sum(b["t"] - a["t"] > GAP for a, b in zip(clean, clean[1:]))
    return clean, counters


def _compressor(row):
    hz = row.get("hz")
    on = row.get("compressor")
    if _num(hz) and hz >= 0:
        if isinstance(on, bool) and on != (hz > 0):
            return None
        return hz > 0
    return on if isinstance(on, bool) else None


def _event(kind, samples, before, after, confidence, evidence, recovery=None):
    a, b = samples[0], samples[-1]
    if not all(r["stamped"] for r in samples):
        evidence = [*evidence, "Device time unavailable for some polls."]
    return dict(
        kind=kind,
        start=a["t"],
        end=b["t"],
        duration_s=b["t"] - a["t"],
        confidence=confidence,
        evidence=evidence,
        before=_sample(before),
        during={k: _mean(r.get(k) for r in samples) for k in TEMPS},
        after=_sample(after),
        recovery_s=recovery,
        open=after is None,
        during_start=_sample(a),
        during_end=_sample(b),
        left_censored=before is None,
        samples=len(samples),
    )


def _runs(block, key):
    cursor = 0
    for value, group in groupby(block, key):
        batch = list(group)
        before = block[cursor - 1] if cursor else None
        cursor += len(batch)
        after = block[cursor] if cursor < len(block) else None
        yield value, batch, before, after


def _detect(block):
    """Restrict all before/after matches and recovery searches to one continuous block."""
    events = []
    heat_times = [r["t"] for r in block if r["mode"] == HEAT]
    barriers = [r["t"] for r in block if r["mode"] in ("Unknown", "Cooling")]
    for mode, batch, before, after in _runs(
        block, lambda r: REPORTED if r["mode"] == CONFIRMED else r["mode"]
    ):
        if mode == REPORTED and any(r["mode"] == CONFIRMED for r in batch):
            mode = CONFIRMED
        evidence = [f"{len(batch)} poll(s) in {mode} mode."]
        first, last = batch[0], batch[-1]
        confidence = "medium" if all(r["stamped"] for r in batch) else "low"
        if mode == CONFIRMED:
            evidence.append("Explicit controller confirmation recorded.")
            confidence = "high"
        if mode == REPORTED:
            evidence.append("Named client status, awaiting controller confirmation.")
        if mode == DHW and _num(first.get("tank")) and _num(last.get("tank")):
            slope = last["tank"] - first["tank"]
            evidence.append(f"Tank change {slope:+.1f} °C.")
        resume = None
        if mode not in (HEAT, "Cooling", "Unknown"):
            i = bisect_right(heat_times, last["t"])
            barrier = bisect_right(barriers, last["t"])
            if i < len(heat_times) and (
                barrier == len(barriers) or barriers[barrier] > heat_times[i]
            ):
                resume = heat_times[i] - last["t"]
        events.append(_event(mode, batch, before, after, confidence, evidence, resume))

    for heat, batch, before, after in _runs(block, lambda r: r["mode"] == HEAT):
        if heat or not before or any(r["mode"] in ("Unknown", "Cooling") for r in batch):
            continue
        elapsed = after["t"] - batch[0]["t"] if after else None
        modes = ", ".join(dict.fromkeys(r["mode"] for r in batch))
        detail = [f"Heating mode changed to {modes}. Demand and heat delivery are unverified."]
        events.append(_event(PAUSE, batch, before, after, "low", detail, elapsed))
        if after:
            events.append(
                _event(
                    RECOVERY,
                    [after],
                    batch[-1],
                    None,
                    "low",
                    ["Heating mode resumed. Water recovery unverified."],
                    elapsed,
                )
            )
            events[-1]["open"] = False

    for on, batch, before, after in _runs(block, _compressor):
        if on is not True:
            continue
        start = before is not None and _compressor(before) is False
        events.append(
            _event(
                "Compressor start" if start else "Compressor running",
                batch,
                before,
                after,
                "medium" if start else "low",
                ["Off-to-on transition observed." if start else "No preceding off reading."],
            )
        )

    # A reversible temperature dip is a candidate only. No raw mode codes are inferred.
    for cold, batch, before, after in _runs(
        block,
        lambda r: (
            r["mode"] == HEAT
            and _num(r.get("flow"))
            and _num(r.get("return_water"))
            and r["return_water"] - r["flow"] >= 2
        ),
    ):
        if cold and before and after and before["mode"] == HEAT and after["mode"] == HEAT:
            low = min(r["flow"] for r in batch)
            if all(_num(r.get("flow")) and r["flow"] >= low + 5 for r in (before, after)):
                events.append(
                    _event(
                        POSSIBLE,
                        batch,
                        before,
                        after,
                        "low",
                        [
                            "Heating mode, flow fell and recovered ≥5 °C with return ≥2 °C above flow.",
                            "Temperature pattern only. Verify against the FTC.",
                        ],
                    )
                )
    return events


def _day(t):
    return datetime.fromtimestamp(t, TZ).date()


def _calendar(rows, events):
    days = {}
    for r in rows:
        day = _day(r["t"])
        d = days.setdefault(
            day,
            dict(
                date=day.isoformat(),
                polls=0,
                observed_s=0,
                heating_s=0,
                interruption_s=0,
                dhw_count=0,
                defrost_count=0,
                interruption_count=0,
                compressor_starts=0,
                compressor_coverage_s=0,
                outdoor=[],
                humidity=[],
            ),
        )
        d["polls"] += 1
        for k in ("outdoor", "humidity"):
            v = r.get(k)
            if _num(v) and (k != "humidity" or 0 <= v <= 100):
                d[k].append(v)

    def spread(start, end, key):
        while start < end:
            day = _day(start)
            boundary = int(datetime.combine(day + timedelta(days=1), time.min, TZ).timestamp())
            stop = min(end, boundary)
            days[day][key] += stop - start
            start = stop

    for a, b in zip(rows, rows[1:]):
        if b["t"] - a["t"] > GAP:
            continue
        spread(a["t"], b["t"], "observed_s")
        if _compressor(a) is not None and _compressor(b) is not None:
            spread(a["t"], b["t"], "compressor_coverage_s")
        if a["mode"] == HEAT:
            spread(a["t"], b["t"], "heating_s")
    for e in events:
        k = {
            DHW: "dhw_count",
            REPORTED: "defrost_count",
            CONFIRMED: "defrost_count",
            PAUSE: "interruption_count",
            "Compressor start": "compressor_starts",
        }.get(e["kind"])
        if k:
            days[_day(e["start"])][k] += 1
        if e["kind"] == PAUSE:
            spread(e["start"], e["after"]["t"] if e["after"] else e["end"], "interruption_s")
    for d in days.values():
        denom = d["heating_s"] + d["interruption_s"]
        d["availability_pct"] = round(100 * d["heating_s"] / denom, 1) if denom else None
        for k in ("outdoor", "humidity"):
            d[k] = _mean(d[k])
    return list(days.values())


def _correlation(daily, key):
    pairs = [
        (d[key], d["interruption_count"] * 3600 / d["observed_s"])
        for d in daily
        if d[key] is not None and d["observed_s"] >= 3600
    ]
    if len(pairs) < 5:
        return None
    try:
        return round(statistics.correlation(*zip(*pairs)), 3)
    except statistics.StatisticsError:
        return None


def _axis(mapping):
    times = sorted(mapping)
    return times, [mapping[t] for t in times]


def _near(axis, t):
    times, items = axis
    return items[bisect_left(times, t - WINDOW) : bisect_right(times, t + WINDOW)]


class _Context:
    """Time-index actual observations only. Never convert reports to a poll stream."""

    def __init__(self, rows, points):
        water = {k: {} for k in ("flow", "return_water", "tank")}
        errors = {}
        modes = {}
        weather = {}

        def error(t, code=None, count=None):
            item = errors.setdefault(t, dict(t=t, codes=[], count=None))
            if (
                code
                and re.fullmatch(r"[a-zA-Z0-9]{1,10}", str(code))
                and str(code) not in item["codes"]
            ):
                item["codes"].append(str(code))
            if count is not None:
                item["count"] = count

        for p in points:
            metric, t, v = p.get("metric"), p.get("t"), p.get("value")
            if not isinstance(metric, str) or not _num(t) or not _num(v):
                continue
            if METRICS.get(metric) in water and -60 <= v <= 110:
                water[METRICS[metric]][t] = v
            elif metric in WEATHER:
                field, lo, hi = WEATHER[metric]
                if lo <= v <= hi:
                    weather.setdefault(t, {})[field] = v
            elif metric == "error_event" and 0 < v <= 1e6 and int(v) == v:
                error(t, count=int(v))
            elif re.fullmatch(r"error_code_[a-zA-Z0-9]{1,10}", metric) and v == 1:
                error(t, code=metric.removeprefix("error_code_"))
            elif metric in MODE_REPORTS and v == 1:
                modes.setdefault(t, set()).add(MODE_REPORTS[metric])
        last_error = None
        for row in rows:
            t = row["t"]
            for field in water:
                if _num(row.get(field)) and field not in row.get("from_report", ()):
                    water[field][t] = row[field]
            if row.get("error") is True:
                code = row.get("error_code")
                if last_error is None or t - last_error[0] > GAP or code != last_error[1]:
                    error(t, code=code)
                last_error = (t, code)
            else:
                last_error = None
        self.water = {k: _axis(v) for k, v in water.items()}
        self.weather = _axis(weather)
        self.bedroom = {
            k:_axis({p["t"]:p["value"] for p in points if p.get("metric")==k
                     and type(p.get("t")) is int and _num(p.get("value"))})
            for k in ("xiaomi_placement_verified","xiaomi_ceiling_temperature","xiaomi_floor_temperature")
        }
        self.errors = _axis(errors)
        self.mode_reports = [
            dict(t=t, kind="Mode report", mode=next(iter(v)) if len(v) == 1 else "Unknown")
            for t, v in sorted(modes.items())
        ]
        self.mode_axis = ([m["t"] for m in self.mode_reports], self.mode_reports)

    def weather_at(self, t):
        times, items = self.weather
        i = bisect_right(times, t) - 1
        if i < 0 or t - times[i] >= WEATHER_AGE:
            return {}
        return {"t": times[i], **items[i]}

    def enrich(self, record):
        t = record["t"]
        evidence = record["evidence"]
        last=[]
        for times,values in self.bedroom.values():
            i=bisect_right(times,t)-1
            if i<0:
                break
            last.append((times[i],values[i]))
        if len(last)==3:
            (start,on),(ct,c),(ft,f)=last
            if on==1 and min(ct,ft)>=max(start,t-600) and abs(ct-ft)<=120 and -40<=c<=85 and -40<=f<=85:
                record["bedroom"]=dict(ceiling=c,floor=f,ceiling_t=ct,floor_t=ft,delta=round(c-f,3))
                evidence.append(f"Outlet {c:g} C, floor {f:g} C, difference {c-f:+.1f} C. Fan state unknown.")
        weather = self.weather_at(t)
        errors = _near(self.errors, t)
        modes = _near(self.mode_axis, t)
        water = {}
        for field, (times, values) in self.water.items():
            left = bisect_left(times, t - WINDOW)
            middle = bisect_right(times, t)
            right = bisect_right(times, t + WINDOW)
            if right == left:
                continue
            water[field] = dict(
                before=values[middle - 1] if middle > left else None,
                before_t=times[middle - 1] if middle > left else None,
                after=values[middle] if middle < right else None,
                after_t=times[middle] if middle < right else None,
                min=min(values[left:right]),
                max=max(values[left:right]),
            )
        record.update(
            window=dict(start=t - WINDOW, end=t + WINDOW),
            water=water,
            weather=weather,
            errors=errors,
            mode_reports=modes,
        )
        if modes:
            nearest = min(modes, key=lambda m: abs(m["t"] - t))
            evidence.append(f"Mode history: {nearest['mode']} ({nearest['t'] - t:+d} s).")
        if "flow" in water:
            field = water["flow"]
            evidence.append(f"System flow in ±10 min: {field['min']:g}–{field['max']:g} °C.")
            if (
                field["before"] is not None
                and t - field["before_t"] <= GAP
                and field["before"] < LOW_FLOW
            ):
                evidence.append(
                    f"Recent flow {field['before']:g} °C below the provisional 28 °C review threshold."
                )
            elif field["min"] < LOW_FLOW:
                evidence.append(
                    "Low system flow nearby. Its timing does not establish flow at this instant."
                )
        else:
            evidence.append("System flow unknown in ±10 min.")
        if "tank" in water:
            tank = water["tank"]
            if tank["before"] is not None and tank["after"] is not None:
                evidence.append(
                    f"Nearest tank readings: {tank['before']:g} to {tank['after']:g} °C."
                )
        if errors:
            codes = sorted({code for item in errors for code in item["codes"]})
            evidence.append(
                f"Error evidence at {len(errors)} timestamp(s) in ±10 min"
                + (" · " + ", ".join(codes) if codes else " · code unknown")
                + "."
            )
        if weather:
            labels = {
                "temperature": "°C",
                "humidity": "% RH",
                "dew_point": "°C dew point",
                "precipitation": "mm",
                "wind": "km/h",
            }
            evidence.append(
                "Barcelona hourly model: "
                + ", ".join(f"{weather[k]:g} {unit}" for k, unit in labels.items() if k in weather)
                + "."
            )


def _candidates(rows, events, context):
    """Automatic review candidates are kept separate from user-reported cold air."""
    result = {}

    def add(t, end, cause, evidence, recovery=None):
        record = dict(
            t=t,
            end=end,
            kind="Interruption candidate",
            cause=cause,
            confidence="low",
            source="automatic",
            cold_air_observed=False,
            evidence=[evidence, "Cold air unverified."],
            recovery_s=recovery,
        )
        context.enrich(record)
        result[t] = record

    for e in events:
        if e["kind"] == PAUSE:
            add(e["start"], e["end"], e["during_start"]["mode"], e["evidence"][0], e["recovery_s"])

    previous = None
    started = None
    for r in rows:
        # Distinct low readings while heating, without interpreting a dipped flow as defrost.
        low = r["mode"] == HEAT and _num(r.get("flow")) and r["flow"] < LOW_FLOW
        if not low or previous is None or r["t"] - previous["t"] > GAP:
            started = None
        elif started is None:
            started = previous["t"]
            add(
                started,
                r["t"],
                "Low system flow",
                "Two heating polls with system flow below 28 °C.",
            )
        else:
            result[started]["end"] = r["t"]
        previous = r if low else None

    times = [r["t"] for r in rows]
    for a, b in zip(context.mode_reports, context.mode_reports[1:]):
        if a["mode"] != HEAT or b["mode"] not in (DHW, "Idle", "Legionella", "Freeze protection"):
            continue
        if b["t"] - a["t"] > WINDOW:
            continue
        # A nearby real poll takes precedence over a historical mode signal.
        if bisect_left(times, b["t"] - GAP) < bisect_right(times, b["t"] + GAP):
            continue
        add(
            b["t"],
            b["t"],
            b["mode"],
            "Two report timestamps within 10 min show heating then "
            + b["mode"]
            + ". No continuous duration is inferred.",
        )
    return [result[t] for t in sorted(result)]


def _incidents(rows, events, marks):
    ts = [r["t"] for r in rows]
    result = []
    dips = [e for e in events if e["kind"] == POSSIBLE]
    dip_times = [e["start"] for e in dips]
    for t in sorted(set(marks)):
        idx = bisect_right(ts, t) - 1
        if idx < 0 or t - ts[idx] > GAP:
            result.append(
                dict(
                    t=t, cause="Unknown", confidence="unknown", evidence=["No nearby earlier poll."]
                )
            )
            continue
        r = rows[idx]
        mode = r["mode"]
        dip = bisect_right(dip_times, r["t"]) - 1
        evidence = [f"{mode} reported {t - r['t']} s before marker."]
        if mode in (DHW, "Legionella", "Freeze protection", CONFIRMED, REPORTED, POSSIBLE):
            cause = mode
        elif dip >= 0 and r["t"] <= dips[dip]["end"]:
            cause = POSSIBLE
        elif mode in ("Idle", "Standby"):
            cause = "Heating inactive"
        elif _num(r.get("inlet")) and _num(r.get("room")) and r["inlet"] <= r["room"]:
            cause = "Inlet at or below room temperature"
        else:
            cause = "Unknown"
        if not r["stamped"]:
            evidence.append("Device time unknown.")
        evidence.append("Timing alone does not establish cause.")
        result.append(
            dict(
                t=t,
                cause=cause,
                confidence="medium"
                if r["stamped"] and cause not in (POSSIBLE, "Unknown")
                else "low",
                evidence=evidence,
                sample=_sample(r),
            )
        )
    return result


def analyze(rows, points, marks):
    rows, coverage = _prepare(rows, points)
    events = []
    start = 0
    for i in range(1, len(rows) + 1):
        if i == len(rows) or rows[i]["t"] - rows[i - 1]["t"] > GAP:
            events.extend(_detect(rows[start:i]))
            start = i
    events.sort(key=lambda e: e["start"])
    context = _Context(rows, points)
    incidents = _incidents(rows, events, marks)
    for incident in incidents:
        incident.update(source="manual", cold_air_observed=True)
        context.enrich(incident)
    candidates = _candidates(rows, events, context)
    for row in rows:
        local = context.weather_at(row["t"])
        if not _num(row.get("humidity")) and "humidity" in local:
            row["humidity"] = local["humidity"]
        if not _num(row.get("outdoor")) and "temperature" in local:
            row["outdoor"] = local["temperature"]
    daily = _calendar(rows, events)
    stats = {
        k: sum(d[k] for d in daily)
        for k in (
            "observed_s",
            "heating_s",
            "dhw_count",
            "defrost_count",
            "interruption_s",
            "interruption_count",
            "compressor_starts",
            "compressor_coverage_s",
        )
    }
    active = stats["heating_s"] + stats["interruption_s"]
    durations = [
        e["recovery_s"] for e in events if e["kind"] == PAUSE and e["recovery_s"] is not None
    ]
    span = stats["compressor_coverage_s"]
    stats.update(
        candidate_count=len(candidates),
        mode_report_count=len(context.mode_reports),
        average_interruption_s=_mean(durations),
        max_interruption_s=max(durations, default=None),
        possible_defrost_count=sum(e["kind"] == POSSIBLE for e in events),
        confirmed_defrost_count=sum(e["kind"] == CONFIRMED for e in events),
        availability_pct=round(100 * stats["heating_s"] / active, 1) if active else None,
        compressor_cycles_per_hour=round(stats["compressor_starts"] * 3600 / span, 2)
        if span >= 3600
        else None,
        outdoor_correlation=_correlation(daily, "outdoor"),
        humidity_correlation=_correlation(daily, "humidity"),
    )
    finished_dhw = [
        e["after"]["t"] - e["start"]
        for e in events
        if e["kind"] == DHW and not e["open"] and not e["left_censored"]
    ]
    distribution = {}
    for kind, group in groupby(sorted(events, key=lambda e: e["kind"]), key=lambda e: e["kind"]):
        batch = list(group)
        spans = [
            e["after"]["t"] - e["start"]
            for e in batch
            if not e["open"] and not e["left_censored"] and e["after"] is not None
        ]
        distribution[kind] = dict(
            count=len(batch),
            complete=len(spans),
            average_s=_mean(spans),
            max_s=max(spans, default=None),
        )
    stats["by_kind"] = distribution
    stats.update(
        dhw_completed=len(finished_dhw),
        average_dhw_s=_mean(finished_dhw),
        max_dhw_s=max(finished_dhw, default=None),
    )
    insights = []
    if finished_dhw:
        long = sum(seconds >= 1800 for seconds in finished_dhw)
        insights.append(
            f"{long} of {len(finished_dhw)} complete DHW periods reached 30 minutes by poll timing. "
            "A timer limit cannot be inferred from these durations."
        )

    complete = [e for e in events if e["kind"] == DHW and not e["open"] and not e["left_censored"]]
    deficits = [
        e["during_start"]["target"] - e["during_start"]["tank"]
        for e in complete
        if all(k in e["during_start"] for k in ("target", "tank"))
    ]
    gaps = (
        [
            b["start"] - a["after"]["t"]
            for a, b in zip(complete, complete[1:])
            if a["after"]["t"] <= b["start"]
        ]
        if not coverage["gaps"]
        else []
    )
    stats["dhw_at_least_30min"] = sum(d >= 1800 for d in finished_dhw)
    stats["dhw_restart_under_60min"] = sum(d < 3600 for d in gaps) if gaps else None
    stats["dhw_mean_start_deficit_c"] = _mean(deficits)
    if deficits:
        insights.append(
            f"{sum(x >= 10 for x in deficits)} of {len(deficits)} observed DHW starts "
            "were at least 10 °C below target. This does not identify the controller trigger."
        )
    if gaps:
        insights.append(
            f"{stats['dhw_restart_under_60min']} of {len(gaps)} consecutive DHW restarts "
            "were less than 60 minutes after a prior period. Check scheduling and overrides."
        )
    if candidates:
        insights.append(
            f"{len(candidates)} automatic review candidate(s). These are not verified draughts."
        )
    if not incidents:
        insights.append(
            "No cold-air markers in this range. Mark a draught to compare it with heating mode."
        )
    else:
        matches = sum(i["cause"] == DHW for i in incidents)
        insights.append(f"{matches} of {len(incidents)} markers followed a recent hot-water poll.")
        if matches:
            insights.append(
                "Compare hot-water schedules and tank recovery with marked times before considering changes."
            )
    if not context.water["flow"][0] and not any(_num(r.get("inlet")) for r in rows):
        insights.append(
            "System flow is missing. Inlet temperature and heat recovery remain unverified."
        )
    if not any(_num(r.get("inlet")) for r in rows):
        insights.append(
            "A timestamped fan-coil inlet probe would distinguish water cooling from fan or valve behavior."
        )
    if stats["possible_defrost_count"] or stats["defrost_count"]:
        insights.append(
            "Compare defrost candidates with controller indications and retain protection settings."
        )
    if coverage["unstamped"]:
        insights.append("Poll timing alone cannot establish device freshness.")
    insights.append(
        "Heating availability is a mode estimate. No operating setting changes are justified by mode data alone."
    )
    return dict(
        events=events,
        incidents=incidents,
        candidates=candidates,
        mode_reports=context.mode_reports,
        stats=stats,
        daily=daily,
        insights=insights,
        coverage=coverage,
    )


def persist(db, src, rows, points, marks):
    """Replace derived records for one source. Supply its entire retained history."""
    result = analyze(rows, points, marks)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS derived_events (
            src TEXT, start INTEGER, kind TEXT, payload TEXT NOT NULL, PRIMARY KEY(src,start,kind))""")
        db.execute("DELETE FROM derived_events WHERE src=?", (src,))
        for key in ("events", "incidents", "candidates", "mode_reports"):
            db.executemany(
                "INSERT INTO derived_events VALUES(?,?,?,?)",
                (
                    (
                        src,
                        item.get("start", item.get("t")),
                        item.get("kind", "Cold air"),
                        json.dumps(item, allow_nan=False),
                    )
                    for item in result[key]
                ),
            )
    return result
