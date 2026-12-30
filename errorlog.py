"""Read the Home ATW error log. Never store account or free-text details."""
import asyncio
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import quote

from aiomelcloudhome.exceptions import MelCloudHomeAuthenticationError
from history import DAYS, epoch
from telemetry import diagnostic, http_status, sync_pause


def parse(payload, now):
    if not isinstance(payload, list):
        raise ValueError("Unexpected fault log")
    events = defaultdict(set)
    clears = set()
    for item in payload:
        if not isinstance(item, dict):
            continue
        row = {str(k).lower(): v for k,v in item.items()}
        t = epoch(row.get("timestamp"))
        if t is None or t > now or t < now - DAYS*86400:
            continue
        raw = row.get("errorcode")
        code = str(raw).strip().upper() if type(raw) in (str,int) else ""
        code = code if re.fullmatch(r"[A-Z0-9]{1,6}",code) else ""
        events[t].add(code)
        end = epoch(row.get("clearedtimestamp"))
        if end is not None and t <= end <= now:
            clears.add((end,code))
    if payload and not events and not any(
        isinstance(r,dict) and (epoch(r.get("timestamp", r.get("Timestamp"))) or now) < now-DAYS*86400
        for r in payload
    ):
        raise ValueError("No usable timestamps")
    result = defaultdict(list)

    def add(metric, t, value=1):
        result[metric].append(dict(time=datetime.fromtimestamp(t,timezone.utc).isoformat(),value=value))

    for t,codes in events.items():
        add("error_event",t,len(codes))
        for code in codes:
            if code:
                add("error_code_"+code,t)
    for t,code in clears:
        add("error_cleared_"+(code or "unknown"),t)
    return dict(result)


async def refresh(client,key,history,source,state):
    clock = time.monotonic()
    due = state.setdefault("_report_due",{})
    reports = state.setdefault("reports",{})
    if sync_pause(history, source, state) or clock < due.get("faults",0):
        return False
    try:
        async with asyncio.timeout(35):
            payload = await client._request("/monitor/atwunit/"+quote(str(key),safe="")+"/errorlog",
                                            method="GET")
        groups = parse(payload,int(time.time()))
        for metric,points in groups.items():
            history.series(source,metric,points)
        count = sum(x["value"] for x in groups.get("error_event",[]))
        reports["faults"] = f"{count} logged in retention window" if payload else "Empty log returned"
        due["faults"] = clock+3600
        state["_fault_failures"] = 0
    except Exception as exc:
        code = http_status(exc)
        n = state["_fault_failures"] = min(7, state.get("_fault_failures",0)+1)
        delay = 21600 if code in (400,404,405,422) else min(21600,300*2**(n-1))
        if code in (401,403,429) or isinstance(exc,MelCloudHomeAuthenticationError):
            delay = max(1800,delay)
            due["all"] = time.monotonic()+delay
            sync_pause(history,source,state)
        due["faults"] = clock+delay
        reports["faults"] = f"{diagnostic(exc)} - retry in {delay//60} min"
    return True
