"""Read-only ATW reports using aiomelcloudhome's authenticated HTTP transport.

No identifier, URL, request, response or exception text is persisted or displayed.
Report history is kept separate from context polls and from direct inlet data.
"""
import asyncio
import math
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiomelcloudhome.exceptions import MelCloudHomeAuthenticationError, MelCloudHomeTimeoutError

UTC = timezone.utc
LOCAL = ZoneInfo("Europe/Madrid")
WATER = "internaltemperatures"
ENERGY = "combined-energy"
COMFORT = "comfort-graph"
COMFORT_IDS = {
    "room_temperature_zone1": "room_temperature",
    "set_temperature_zone1": "room_target",
    "outdoor_temperature": "outdoor_temperature",
    "outside_temperature": "outdoor_temperature",
    "room_temperature_zone2": "room_temperature_zone2",
    "set_temperature_zone2": "room_target_zone2",
}
WATER_IDS = {"flow_temperature", "return_temperature", "tank_water_temperature", "set_tank_water_temperature"}
ENERGY_IDS = {"interval_energy_consumed": "energy_consumed", "interval_energy_produced": "energy_produced"}
ZONE_IDS = {f"{kind}_temperature_zone{zone}" for kind in ("flow", "return") for zone in (1, 2)}


def http_status(error):
    """The Home client wraps aiohttp exceptions. Inspect status codes only."""
    for _ in range(5):
        if error is None:
            break
        value = getattr(error, "status", None)
        if isinstance(value, int) and 100 <= value < 600:
            return value
        error = error.__cause__ or error.__context__
    return None


def diagnostic(error):
    status = http_status(error)
    if status:
        return f"HTTP {status}"
    if isinstance(error, MelCloudHomeAuthenticationError):
        return "Sign-in required"
    if isinstance(error, (TimeoutError, MelCloudHomeTimeoutError)):
        return "Timed out"
    if isinstance(error, (ValueError, KeyError, TypeError)):
        return "Unexpected data format"
    return "Report unavailable"


def report_time(raw):
    """ATW report x labels use controller local time. Reject ambiguous DST labels."""
    if not isinstance(raw, str) or len(raw) < 16:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            first = dt.replace(tzinfo=LOCAL, fold=0)
            second = dt.replace(tzinfo=LOCAL, fold=1)
            if first.utcoffset() != second.utcoffset():
                return None  # Autumn repeat or spring gap, no explicit offset.
            dt = first
        return dt.astimezone(UTC)
    except (ValueError, OverflowError):
        return None


def _keys(obj):
    return {str(k).casefold(): v for k, v in obj.items()} if isinstance(obj, dict) else {}


def parse_report(payload, kind, start, end, *, zone2=False):
    """Parse only known ATW chart identifiers, normalize offsets, drop synthetic endpoints."""
    if kind not in (WATER, ENERGY, COMFORT):
        raise ValueError("Unknown report")
    if not payload:
        return {}
    if not isinstance(payload, list):
        raise ValueError("Invalid report")
    output = {}
    seen = False
    for part in payload:
        part = _keys(part)
        echo = report_time(part.get("to"))
        datasets = part.get("datasets")
        if not isinstance(datasets, list):
            raise ValueError("Missing datasets")
        if not datasets:
            seen = True
        for dataset in datasets:
            dataset = _keys(dataset)
            metric = str(dataset.get("id", "")).casefold()
            if kind == ENERGY:
                metric = ENERGY_IDS.get(metric)
                if metric is None:
                    continue
            elif kind == COMFORT:
                metric = COMFORT_IDS.get(metric)
                if metric is None or (not zone2 and metric.endswith("_zone2")):
                    continue
            elif metric not in WATER_IDS and not (metric in ZONE_IDS and (zone2 or metric.endswith("_zone1"))):
                continue
            seen = True
            series = output.setdefault(metric, {})
            for item in dataset.get("data") or []:
                point = _keys(item)
                stamp = report_time(point.get("x"))
                if not stamp or not start <= stamp < end or stamp == echo:
                    continue
                raw = point.get("y")
                if isinstance(raw, bool):
                    continue
                try:
                    value = float(raw)
                except (TypeError, ValueError, OverflowError):
                    continue
                if not math.isfinite(value):
                    continue
                if kind != ENERGY and not -60 <= value <= 110:
                    continue
                if kind == ENERGY and value < 0:
                    continue
                series[stamp.isoformat()] = value
    if not seen:
        raise ValueError("No matching dataset IDs")
    # The single-zone report has been observed to carry a constant, spurious
    # 25 C for the zone suffix. Keep any non-placeholder Zone 1 series distinct.
    if kind == WATER and not zone2:
        output = {k:v for k,v in output.items()
                  if not k.endswith("_zone1") or any(value != 25 for value in v.values())}
    return {metric: [{"time": t, "value": v} for t, v in sorted(series.items())]
            for metric, series in output.items()}


def _utc(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.0000000Z")


async def read_report(client, key, kind, start, end, *, zone2=False, now=None):
    """Only the allowlisted report paths are used. The pinned client handles auth itself."""
    if kind not in (WATER, ENERGY, COMFORT):
        raise ValueError("Unknown report")
    params = {"unitId": key, "period": "Daily" if kind == ENERGY else "Hourly",
              "from": _utc(start), "to": _utc(end)}
    async with asyncio.timeout(35):
        payload = await client._request("/report/v1/" + kind, method="GET", params=params)
    # Do not show any forward-filled hour after the present.
    return parse_report(payload, kind, start, min(end, now or datetime.now(UTC)), zone2=zone2)


def windows(now, previous=False):
    """One local calendar day per query. DST transitions can change the UTC span."""
    midnight = now.astimezone(LOCAL).replace(hour=0, minute=0, second=0, microsecond=0)
    if previous:
        midnight -= timedelta(days=1)
    start = midnight.astimezone(UTC)
    end = (midnight + timedelta(days=1)).astimezone(UTC)
    water_end = min(now.replace(microsecond=0), end - timedelta(seconds=1))
    return [(WATER, start, water_end), (ENERGY, start, end)]


def sync_pause(history, source, state):
    """Share per-source auth/rate limits across processes using wall-clock deadlines."""
    db = history.db
    due = state.setdefault("_report_due", {})
    now, mono = time.time(), time.monotonic()
    deadline = due.get("all", 0)
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS report_pauses(
            src TEXT PRIMARY KEY, expires REAL NOT NULL)""")
        if deadline > mono and deadline > state.get("_synced_pause",0):
            db.execute("""INSERT INTO report_pauses VALUES(?,?)
                ON CONFLICT(src) DO UPDATE SET expires=max(expires,excluded.expires)""",
                       (source, now + deadline - mono))
        row = db.execute("SELECT expires FROM report_pauses WHERE src=?", (source,)).fetchone()
    if row and row[0] > now:
        deadline = max(deadline, mono + row[0] - now)
        due["all"] = deadline
    state["_synced_pause"] = deadline
    return max(0, math.ceil(deadline - mono))


async def refresh(client, key, history, source, state, first):
    """Independent retry policy per series group. No retry loop on an invalid measure."""
    now = datetime.now(UTC)
    clock = time.monotonic()
    report = state.setdefault("reports", {})
    due = state.setdefault("_report_due", {})
    errors = state.setdefault("_report_errors", {})
    if sync_pause(history, source, state):
        report["history"] = "Reports paused after authentication or rate limit"
        return
    report.pop("history",None)
    today = now.astimezone(LOCAL).date()
    jobs = [(kind, start, end, False) for kind, start, end in windows(now)]
    previous_done = state.setdefault("_report_previous", {})
    jobs.extend((kind, start, end, True) for kind, start, end in windows(now, previous=True)
                if first or previous_done.get(kind) != today)
    attempted = set()
    for kind, start, end, previous in jobs:
        if start >= end or clock < due.get(kind, 0):
            continue
        label = ("Prior day " if previous else "") + ("water" if kind == WATER else "energy")
        try:
            groups = await read_report(client, key, kind, start, end, zone2=state.get("_zone2") is True, now=now)
            counts = {metric: history.series(source, metric, samples)
                      for metric, samples in groups.items() if samples}
            report[label] = ", ".join(f"{name} {n}" for name, n in counts.items()) or "No values"
            attempted.add(kind)
            if previous:
                previous_done[kind] = today
            errors[label] = 0
        except Exception as exc:
            code = http_status(exc)
            errors[label] = min(7, errors.get(label, 0) + 1)
            delay = 21600 if code in (400, 404, 405, 422) else min(10800, 300 * 2 ** (errors[label]-1))
            if code in (401, 403, 429) or isinstance(exc, MelCloudHomeAuthenticationError):
                delay = max(delay, 1800)
                due["all"] = time.monotonic() + delay
                sync_pause(history, source, state)
            due[kind] = clock + delay
            report[label] = f"{diagnostic(exc)} · retry in at least {delay//60} min"
            if due.get("all", 0) > clock:
                break
        await asyncio.sleep(2)
    if ENERGY in attempted:
        due[ENERGY] = max(due.get(ENERGY, 0), clock + 1800)


def source_key(service, email, unit):
    """Match the original collector's account and unit boundary."""
    import hashlib
    return hashlib.sha256(f"{service}/{email.lower()}/{unit}".encode()).hexdigest()


def zone2_capability(unit):
    flag = getattr(getattr(unit, "capabilities", None), "has_zone2", None)
    if flag is None:
        flag = getattr(unit, "has_zone2", None)
    return flag if isinstance(flag, bool) else None


async def import_once(client, email, history):
    """Read one Home unit into an already-established, matching local archive."""
    async with asyncio.timeout(90):
        context = await client.get_context()
    units = [u for b in context.buildings for u in b.air_to_water_units]
    if len(units) != 1:
        return {"source": "Expected exactly one air-to-water unit"}
    unit = units[0]
    source = source_key("Home", email, unit.id)
    if not history.db.execute("SELECT 1 FROM polls WHERE src=? LIMIT 1", (source,)).fetchone():
        return {"source": "No matching Home archive. Wait for one successful context poll."}
    state = {"reports": {}, "_zone2": zone2_capability(unit)}
    await refresh(client, unit.id, history, source, state, True)
    return state["reports"]


async def run_once():
    import logging
    from aiomelcloudhome import MELCloudHome
    from history import History, ROOT
    import vault
    # This process has no reason to output any HTTP client or OAuth diagnostics.
    logging.disable(logging.CRITICAL)
    try:
        pair = vault.load("Home")
    except Exception:
        print("Windows Credential Manager unavailable in this process.")
        return 2
    if not pair:
        print("No saved Home login for this Windows user.")
        return 2
    path = ROOT / "tracker.sqlite"
    if not path.is_file():
        print("No existing archive. Start the dashboard and wait for one Home poll.")
        return 2
    try:
        history = History(path)
        try:
            async with MELCloudHome(username=pair[0], password=pair[1]) as client:
                results = await import_once(client, pair[0], history)
        finally:
            history.db.close()
        for label, message in results.items():
            print(f"{label}: {message}")
        return 0 if any("temperature " in v or "energy_consumed " in v or "energy_produced " in v
                        for v in results.values()) else 1
    except Exception as exc:
        print(diagnostic(exc))
        return 1


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Fetch two days of read-only Home ATW reports into a matching tracker archive.")
    parser.add_argument("--once", action="store_true", required=True, help="run once with saved Windows Home credentials")
    parser.parse_args()
    raise SystemExit(asyncio.run(run_once()))
