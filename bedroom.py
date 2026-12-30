"""Read-only bedroom thermometer history.

CSV format: time,placement,temperature,humidity. Time is ISO-8601 with Z or
a numeric offset. Placement is ceiling or floor. Temperature is in Celsius,
humidity is percent RH. Omit a measurement column if only one is available.
Use --placement when one sensor's file has no placement column.

    python bedroom.py --csv readings.csv --check
    python bedroom.py --csv readings.csv

Only the second command writes. It requires the live local Home feed.
The placement labels alone do not verify where the devices are installed.
"""

import argparse
from bisect import bisect_right
from contextlib import closing
import csv
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler

from history import DAYS, History, ROOT
from weather import match_source

POSITIONS = ("ceiling", "floor")
LIMITS = {"temperature": (-40, 85), "humidity": (0, 100)}
METRICS = {f"xiaomi_{p}_{k}": (p, k) for p in POSITIONS for k in LIMITS}
MAX_SAMPLES = 1_000_000


def _now(value):
    if value is None:
        return int(time.time())
    if type(value) is not int or value < 0:
        raise ValueError("now must be UTC epoch seconds")
    return value


def _time(item):
    if "t" in item and "time" in item:
        raise ValueError("supply exactly one measurement timestamp")
    if "t" in item:
        t = item["t"]
        if type(t) is not int or t < 0:
            raise ValueError("t must be UTC epoch seconds")
        return t
    text = item.get("time")
    if not isinstance(text, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.0{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})", text
    ):
        raise ValueError("expected an ISO date and time with a UTC offset and whole seconds")
    if text[-1] != "Z":
        zone = text[-6:].replace(":", "")[-5:]
        if int(zone[-2:]) >= 60 or int(zone[1:]) > 1400 or zone == "-0000":
            raise ValueError("invalid or unknown UTC offset")
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError("invalid measurement time") from exc


def _value(field, v):
    if type(v) not in (int, float, str):
        raise ValueError(f"invalid {field}")
    if isinstance(v, str) and not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", v.strip()):
        raise ValueError(f"expected decimal {field}")
    try:
        num = float(v)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"invalid {field}") from exc
    lo, hi = LIMITS[field]
    if not math.isfinite(num) or not lo <= num <= hi:
        raise ValueError(f"{field} must be between {lo} and {hi}")
    return num


def _validated(samples, now):
    unique = {}
    for i, sample in enumerate(samples, 1):
        try:
            if i > MAX_SAMPLES:
                raise ValueError("too many samples in one import")
            if not isinstance(sample, dict) or set(sample) - {"placement", "t", "time", *LIMITS}:
                raise ValueError("unexpected sample fields")
            position = sample.get("placement")
            if position not in POSITIONS:
                raise ValueError("placement must be ceiling or floor")
            t = _time(sample)
            if not now - DAYS * 86400 <= t <= now:
                raise ValueError("time is in the future or outside retention")
            used = False
            for field in LIMITS:
                value = sample.get(field)
                if value in ("", None):
                    continue
                value = _value(field, value)
                key = (f"xiaomi_{position}_{field}", t)
                if key in unique and unique[key] != value:
                    raise ValueError("conflicting readings for one sensor timestamp")
                unique[key] = value
                used = True
            if not used:
                raise ValueError("missing temperature and humidity")
        except ValueError as exc:
            raise ValueError(f"Sample {i}: {exc}") from exc
    return unique


def store(history, source, samples, *, now=None):
    """Write observed values for an already matched source. Validate the entire batch first."""
    if not isinstance(source, str) or not source or source == "Live":
        raise ValueError("use the matched native source")
    pending = _validated(samples, _now(now))
    if not pending:
        return 0
    start = min(t for _, t in pending)
    end = max(t for _, t in pending)
    with history.db:
        history.db.execute("BEGIN IMMEDIATE")
        for metric, t, value in history.db.execute(
            """SELECT metric,t,value FROM reports
               WHERE src=? AND coalesce(t,received) BETWEEN ? AND ?
               AND metric IN (?,?,?,?)""",
            (source, start, end, *METRICS),
        ):
            if (metric, t) in pending:
                if pending[metric, t] != value:
                    raise ValueError("Stored thermometer history conflicts with this import")
                del pending[metric, t]
        received=int(time.time())
        history.db.executemany("INSERT INTO reports VALUES(?,?,?,?,?,?)", (
            (source,metric,datetime.fromtimestamp(t,timezone.utc).isoformat(),t,v,received)
            for (metric,t),v in pending.items()))
    return len(pending)


def _pairs(ceiling, floor, skew):
    """Pair from newest to oldest, dropping the newer side if the gap is too large."""
    high = sorted(ceiling, reverse=True)
    low = sorted(floor, reverse=True)
    i = j = 0
    pairs = []
    while i < len(high) and j < len(low):
        a, b = high[i], low[j]
        if a - b > skew:
            i += 1
        elif b - a > skew:
            j += 1
        else:
            if ceiling[a] is not None and floor[b] is not None:
                pairs.append(
                    dict(
                        t=max(a, b),
                        ceiling_t=a,
                        floor_t=b,
                        ceiling=ceiling[a],
                        floor=floor[b],
                        delta=round(ceiling[a] - floor[b], 3),
                    )
                )
            i += 1
            j += 1
    return pairs[::-1]


def analyze(points, *, now=None, placement_verified=False, max_skew=120, max_age=600):
    """Return each sensor's latest observation and, if verified, paired ceiling minus floor.

    Historical pairs are available even if the current observations expired.
    The live delta always requires the newest reading from both sensors.
    """
    now = _now(now)
    if type(max_age) is not int or type(max_skew) is not int or not 0 <= max_skew <= max_age:
        raise ValueError("expected 0 <= max_skew <= max_age in seconds")
    markers = {}
    values = {name: {} for name in METRICS}
    for p in points:
        key = p.get("metric")
        t = p.get("t")
        if type(t) is not int or not 0 <= t <= now:
            continue
        if key == "xiaomi_placement_verified":
            markers[t] = markers.get(t, True) and p.get("value") == 1
        if key not in METRICS:
            continue
        try:
            v = _value(METRICS[key][1], p.get("value"))
            if "stamp" in p and _time({"time": p["stamp"]}) != t:
                v = None
        except ValueError:
            v = None
        bucket = values[key]
        bucket[t] = v if bucket.get(t, v) == v else None

    latest = {p: {} for p in POSITIONS}
    for metric, series in values.items():
        position, field = METRICS[metric]
        if series:
            t = max(series)
            latest[position][field] = dict(
                t=t, value=series[t], fresh=series[t] is not None and now - t <= max_age
            )

    # A placement marker starts a new interval. Never pair across intervals.
    boundaries = sorted(markers)
    verified = [placement_verified is True] + [markers[t] for t in boundaries]
    intervals = {}
    for side, position in enumerate(POSITIONS):
        for t, value in values[f"xiaomi_{position}_temperature"].items():
            index = bisect_right(boundaries, t)
            if verified[index] and value is not None:
                intervals.setdefault(index, ({}, {}))[side][t] = value
    result = dict(
        placement_verified=verified[-1],
        latest=latest,
        delta=None,
        pairs=[],
        approximate=None,
        approximate_pairs=[],
        status="Placement unverified",
    )
    for index in sorted(intervals):
        high, low = intervals[index]
        strict = _pairs(high, low, max_skew)
        result["pairs"].extend(strict)
        for pair in strict:
            del high[pair["ceiling_t"]], low[pair["floor_t"]]
        result["approximate_pairs"].extend(_pairs(high, low, 600))
    if not verified[-1]:
        return result
    a, b = (latest[p].get("temperature") for p in POSITIONS)
    if not a or not b:
        result["status"] = "Missing temperature"
    elif boundaries and min(a["t"], b["t"]) < boundaries[-1]:
        result["status"] = "Waiting for readings after placement"
        return result
    elif a["value"] is None or b["value"] is None:
        result["status"] = "Invalid or conflicting temperature"
    elif not a["fresh"] or not b["fresh"]:
        result["status"] = "Stale temperature"
    elif abs(a["t"] - b["t"]) > max_skew:
        result["status"] = "Readings too far apart"
    else:
        result["status"] = "Paired"
        result["delta"] = result["pairs"][-1]["delta"]
    if (result["delta"] is None and a and b and a["value"] is not None and b["value"] is not None
            and now - min(a["t"], b["t"]) <= 1200 and abs(a["t"] - b["t"]) <= 600):
        result["approximate"] = _pairs({a["t"]: a["value"]}, {b["t"]: b["value"]}, 600)[0]
    return result


def read_csv(path, placement=None):
    """Stream normalized rows. Reject unrecognized columns and ambiguous placement."""
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        headers = reader.fieldnames or []
        allowed = {"time", *LIMITS}
        if placement is None:
            allowed.add("placement")
        if (
            set(headers) - allowed
            or len(headers) != len(set(headers))
            or "time" not in headers
            or not set(headers).intersection(LIMITS)
            or (placement is None and "placement" not in headers)
        ):
            raise ValueError("Expected time, placement, temperature and/or humidity columns")
        for row in reader:
            if None in row or None in row.values():
                raise ValueError("Mismatched column count")
            if placement is not None:
                row["placement"] = placement
            yield row


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def import_csv(history, data, path, *, placement=None, now=None):
    now = _now(now)
    source = match_source(history, data)
    if not 0 <= now - data["rows"][-1]["t"] <= 180:
        raise ValueError("The matched Home feed is stale")
    return store(history, source, read_csv(path, placement), now=now)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--placement", choices=POSITIONS)
    parser.add_argument("--check", action="store_true", help="Validate offline without writing")
    args = parser.parse_args()
    now = int(time.time())
    try:
        if args.check:
            unique = _validated(read_csv(args.csv, args.placement), now)
            if not unique:
                raise ValueError("No thermometer readings")
            print(json.dumps({"valid_values": len(unique)}))
            return
        path = ROOT / "tracker.sqlite"
        if not path.is_file():
            raise SystemExit("Local history not found")
        url = f"http://127.0.0.1:18793/data?service=Home&from={now - 600}"
        with build_opener(ProxyHandler({}), _NoRedirect()).open(url, timeout=5) as response:
            data = json.load(response)
        history = History(path)
        with closing(history.db):
            written = import_csv(history, data, args.csv, placement=args.placement)
        print(json.dumps({"written": written}))
    except (csv.Error, UnicodeError, KeyError, TypeError, OSError, sqlite3.Error):
        raise SystemExit("Check the CSV format, history and local tracker.") from None
    except ValueError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
