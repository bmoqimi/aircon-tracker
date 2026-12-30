"""Resumable read-only Home history. One bounded report request per step."""
import argparse
import asyncio
import logging
import os
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from aiomelcloudhome import MELCloudHome
from aiomelcloudhome.exceptions import MelCloudHomeAuthenticationError

from history import DAYS, ROOT, History
from telemetry import (COMFORT, WATER, ENERGY, LOCAL, UTC, _keys, diagnostic,
                       http_status, read_report, report_time, source_key, zone2_capability, sync_pause)

MODES = "operationmode"
KINDS = (WATER, COMFORT, ENERGY, MODES)
LIMIT = min(400, DAYS)
INTERVAL = 30
MODE_NAMES = {"Stop": "idle", "HotWater": "hot_water", "Heating": "space_heating",
              "Heat": "space_heating", "HeatZones": "space_heating", "Cooling": "cooling",
              "Cool": "cooling", "LegionellaPrevention": "legionella", "FreezeStat": "freeze_protection"}


def mode_points(payload, key, start, end):
    """Only named transitions. Unqualified timestamps are kept unaligned by default."""
    if not payload:
        return {}
    batches = _keys(payload).get("operationmodedata")
    if not isinstance(batches, list):
        raise ValueError("Missing mode history")
    tz = os.getenv("ECODAN_MODE_TIMEZONE", "")
    if tz not in ("", "UTC", "Europe/Madrid"):
        raise ValueError("Unknown mode timezone")
    groups = {}
    seen = set()
    for batch in batches:
        batch = _keys(batch)
        device = batch.get("deviceid")
        if device is not None and str(device) != str(key):
            continue
        for item in batch.get("values") or []:
            point = _keys(item)
            name = MODE_NAMES.get(str(point.get("mode")))
            raw = point.get("time")
            if not name or not isinstance(raw, str) or len(raw) < 16:
                continue
            try:
                stamp = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if not stamp.tzinfo and tz == "Europe/Madrid":
                    stamp = report_time(raw)
                    if stamp is None:
                        continue
                elif not stamp.tzinfo and tz == "UTC":
                    stamp = stamp.replace(tzinfo=UTC)
                if stamp.tzinfo:
                    stamp = stamp.astimezone(UTC)
                    if not start <= stamp < end:
                        continue
                elif not start.replace(tzinfo=None) <= stamp < end.replace(tzinfo=None):
                    continue
            except (ValueError, OverflowError):
                continue
            label = stamp.isoformat()
            if (name, label) not in seen:
                groups.setdefault("mode_" + name, []).append({"time": label, "value": 1})
                seen.add((name, label))
    return groups


async def get_day(client, key, kind, day, now, zone2):
    if kind == MODES:
        tz = LOCAL if os.getenv("ECODAN_MODE_TIMEZONE") == "Europe/Madrid" else UTC
        start = datetime.combine(day, datetime.min.time(), tz)
        end = min(start + timedelta(days=1), now.astimezone(tz))
        if end <= start:
            return {}
        params = {"from": start.strftime("%Y-%m-%d %H:%M"), "to": end.strftime("%Y-%m-%d %H:%M")}
        async with asyncio.timeout(35):
            data = await client._request("/telemetry/telemetry/operationmode/" + quote(str(key), safe=""),
                                         method="GET", params=params)
        return mode_points(data, key, start.astimezone(UTC), end.astimezone(UTC))
    start = datetime.combine(day, datetime.min.time(), LOCAL)
    end = (start + timedelta(days=1)).astimezone(UTC)
    if kind != ENERGY:
        end = min(end - timedelta(seconds=1), now.replace(microsecond=0))
    return await read_report(client, key, kind, start.astimezone(UTC), end, zone2=zone2, now=now)


def _prepare(db):
    db.execute("""CREATE TABLE IF NOT EXISTS backfill_days(
        src TEXT, day TEXT, kind TEXT, status TEXT, points INTEGER,
        failures INTEGER, due INTEGER, PRIMARY KEY(src,day,kind))""")
    db.execute("""CREATE TABLE IF NOT EXISTS backfill_gate(
        src TEXT PRIMARY KEY, due INTEGER NOT NULL)""")


def _pick(db, src, now, days, prefer_recheck=False):
    """Serialize claims in SQLite. Never hold a transaction during an HTTP request."""
    ts = int(now.timestamp())
    today = now.astimezone(LOCAL).date()
    cutoff = (today - timedelta(days=LIMIT)).isoformat()
    with db:
        _prepare(db)
        db.execute("INSERT OR IGNORE INTO backfill_gate VALUES(?,0)", (src,))
        gate = db.execute("SELECT due FROM backfill_gate WHERE src=?", (src,)).fetchone()[0]
        if gate > ts:
            return None, gate - ts
        db.execute("DELETE FROM backfill_days WHERE src=? AND day<?", (src,cutoff))
        checks = {}
        blocked = {}
        for day, kind, status, failures, due in db.execute(
                "SELECT day,kind,status,failures,due FROM backfill_days WHERE src=?", (src,)):
            checks[day,kind] = (status, failures, due)
            if failures and due > ts:
                blocked[kind] = max(blocked.get(kind,0),due)
        # Alternate overdue retries with new work. A long empty history must
        # neither lock out delayed publications nor monopolize the queue.
        fresh = recheck = None
        for offset in range(days):
            day = today - timedelta(days=offset)
            for kind in KINDS:
                if kind in blocked:
                    continue
                old = checks.get((day.isoformat(),kind))
                if not old:
                    if fresh is None:
                        fresh = (day, kind, 0)
                    continue
                status, failures, due = old
                if due > ts or (status == "done" and offset > 2):
                    continue
                if recheck is None or due < recheck[0]:
                    recheck = (due,(day,kind,failures))
        job = recheck[1] if recheck and (prefer_recheck or not fresh) else fresh
        if job:
            db.execute("UPDATE backfill_gate SET due=? WHERE src=?", (ts+90,src))
            return job, 0
    return None, min(blocked.values())-ts if blocked else 0


async def step(client, key, history, source, state):
    """Attempt a single historical window. A caller may invoke this on each Home poll."""
    now = datetime.now(UTC)
    reports = state.setdefault("reports", {})
    days = max(1, min(int(state.get("_backfill_days", LIMIT)), LIMIT))
    wait = sync_pause(history, source, state)
    if wait:
        reports["backfill"] = f"Reports paused · retry in {wait}s"
        return {"status": "paused", "wait": wait}
    counter = state.get("_backfill_turn", 0)
    job, wait = _pick(history.db, source, now, days, counter%4 == 3)
    if job is None:
        if wait > 90:
            reports["backfill"] = f"Failed windows pending · retry in {wait}s"
        elif not wait:
            reports["backfill"] = f"No windows currently due in {days}-day range"
        return {"status": "paused" if wait else "complete", "wait": wait}
    state["_backfill_turn"] = counter+1
    day, kind, failures = job
    count, gate, due = 0, INTERVAL, 0
    try:
        groups = await get_day(client, key, kind, day, now, state.get("_zone2") is True)
        cutoff = now - timedelta(days=days)
        for metric, series in groups.items():
            samples = [p for p in series if p["time"] >= cutoff.isoformat()]
            count += history.series(source, metric, samples)
        failures = 0
        status = "done" if count else "empty"
        age = (now.astimezone(LOCAL).date() - day).days
        if age == 0:
            status = "partial"
            due = int(now.timestamp()) + 3600
        elif age <= 2:
            due = int(now.timestamp()) + 21600
        elif count == 0:
            due = int(now.timestamp()) + 7*86400
        description = f"{count} points"
    except Exception as exc:
        failures += 1
        status = "failed"
        code = http_status(exc)
        delay = min(21600, 300 * 2 ** min(7,failures-1))
        if code in (400,404,405,422) or isinstance(exc, ValueError):
            delay = 86400
        if code in (401,403,429) or isinstance(exc, MelCloudHomeAuthenticationError):
            gate = delay = max(1800,delay)
            state.setdefault("_report_due",{})["all"] = time.monotonic() + delay
            sync_pause(history, source, state)
        due = int(time.time()) + delay
        description = f"{diagnostic(exc)} · delayed {delay//60} min"
    with history.db:
        history.db.execute("INSERT OR REPLACE INTO backfill_days VALUES(?,?,?,?,?,?,?)",
                           (source, day.isoformat(),kind,status,count,failures,due))
        history.db.execute("UPDATE backfill_gate SET due=? WHERE src=?", (int(time.time())+gate,source))
    reports["backfill"] = f"{day} · {kind} · {description}"
    return {"status":status,"wait":gate,"points":count,"day":day.isoformat(),"kind":kind}


async def run(client, email, history, days, steps):
    async with asyncio.timeout(90):
        ctx = await client.get_context()
    units = [u for b in ctx.buildings for u in b.air_to_water_units]
    if len(units) != 1:
        print("Expected exactly one air-to-water unit.")
        return 2
    unit = units[0]
    src = source_key("Home", email, unit.id)
    if not history.db.execute("SELECT 1 FROM polls WHERE src=? LIMIT 1",(src,)).fetchone():
        print("No matching Home archive. Wait for one successful context poll.")
        return 2
    state = {"_zone2":zone2_capability(unit), "_backfill_days":days, "reports":{}}
    import errorlog
    if sync_pause(history,src,state):
        print("Reports paused after authentication or rate limit. Checkpoints saved.")
        return 1
    try:
        attempted = await errorlog.refresh(client,unit.id,history,src,state)
        if attempted:
            print("Error history:",state["reports"].get("faults","No status available"))
        if sync_pause(history,src,state):
            print("Reports paused after authentication or rate limit. Checkpoints saved.")
            return 1
    except Exception as exc:
        print("Error history unavailable:", diagnostic(exc))
        if http_status(exc) in (401,403,429) or isinstance(exc,MelCloudHomeAuthenticationError):
            state.setdefault("_report_due",{})["all"] = time.monotonic()+1800
            sync_pause(history,src,state)
            return 1
    await asyncio.sleep(2)
    attempts = 0
    failed = False
    while attempts < steps:
        result = await step(client,unit.id,history,src,state)
        if result["status"] == "complete":
            print(state["reports"]["backfill"])
            return 0
        if result["status"] == "failed":
            failed = True
        if result["status"] != "paused":
            attempts += 1
            print(state["reports"]["backfill"],flush=True)
        if result["wait"] > 90:
            print("Backfill paused. Checkpoints saved.")
            return 1
        if attempts < steps:
            await asyncio.sleep(max(1,result["wait"]))
    return int(failed)


async def cli(args):
    import vault
    logging.disable(logging.CRITICAL)
    try:
        pair = vault.load("Home")
    except Exception:
        print("Windows Credential Manager unavailable in this process.")
        return 2
    if not pair or not (ROOT/"tracker.sqlite").is_file():
        print("A saved Windows Home login and an existing archive are required.")
        return 2
    try:
        history = History()
        try:
            async with MELCloudHome(username=pair[0],password=pair[1]) as client:
                return await run(client,pair[0],history,args.days,args.steps)
        finally:
            history.db.close()
    except Exception as exc:
        print(diagnostic(exc))
        return 1


if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Resume read-only Home report imports using saved Windows credentials.")
    parser.add_argument("--days",type=int,default=LIMIT,help="Calendar dates including today, up to 400 or configured retention")
    parser.add_argument("--steps",type=int,default=LIMIT*len(KINDS),help="Maximum report windows this run")
    args=parser.parse_args()
    if not 1<=args.days<=LIMIT or args.steps<1:
        parser.error(f"Choose 1 to {LIMIT} days and at least one step")
    try:
        raise SystemExit(asyncio.run(cli(args)))
    except KeyboardInterrupt:
        print("Stopped. Completed report windows were saved.")
