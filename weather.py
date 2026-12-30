"""Public Barcelona weather only. Never send a unit, account or local device address."""
import argparse
import asyncio
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPException
import json
import math
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler

from history import DAYS, History, ROOT

HOUR = 3600
DAY = HOUR * 24


def next_refresh(now=None):
    """Wait for the next clock hour, independent of collector start time."""
    now = time.time() if now is None else now
    return HOUR - now % HOUR


FEEDS = {
    "archive": "https://archive-api.open-meteo.com/v1/archive",
    "recent": "https://api.open-meteo.com/v1/forecast",
}
FIELDS = {
    "temperature_2m": ("weather_temperature", "°C", -80, 65),
    "relative_humidity_2m": ("weather_humidity", "%", 0, 100),
    "dew_point_2m": ("weather_dew_point", "°C", -100, 65),
    "precipitation": ("weather_precipitation", "mm", 0, 1000),
    "wind_speed_10m": ("weather_wind", "km/h", 0, 500),
}


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc)


def parse(payload, start, end):
    """Only hourly UTC points inside the requested half-open range."""
    units = payload["hourly_units"]
    data = payload["hourly"]
    times = data["time"]
    if payload.get("utc_offset_seconds") != 0 or units["time"] != "unixtime":
        raise ValueError("unexpected time format")
    if not isinstance(times, list) or len(times) > 402 * 24:
        raise ValueError("invalid weather range")
    result = {}
    for key, (metric, unit, low, high) in FIELDS.items():
        values = data[key]
        if units[key] != unit or not isinstance(values, list) or len(times) != len(values):
            raise ValueError("unexpected unit or data length")
        group = result[metric] = {}
        for t, value in zip(times, values):
            if type(t) is not int or t % HOUR or not start <= t < end:
                continue
            if type(value) in (float, int) and low <= value <= high and math.isfinite(value):
                group[t] = value
    return result


def _fetch(feed, start, end):
    query = urlencode(dict(latitude=41.39, longitude=2.17, hourly=",".join(FIELDS),
                           timeformat="unixtime", timezone="GMT",
                           start_date=utc(start).date(), end_date=utc(end-1).date()))
    with build_opener().open(FEEDS[feed] + "?" + query, timeout=30) as res:
        return parse(json.loads(res.read(4_000_000)), start, end)


async def _download(feed, start, end):
    for attempt in range(3):
        try:
            return await asyncio.to_thread(_fetch, feed, start, end)
        except (OSError, HTTPException) as exc:
            if isinstance(exc, HTTPError):
                exc.close()
            if attempt == 2 or (isinstance(exc, HTTPError) and exc.code < 500):
                raise
            await asyncio.sleep(2**(attempt+1))


def _plan(db, source, start, end, today):
    """Merge consecutive incomplete UTC days. Reconcile estimates after seven days."""
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS weather_cache(
            src TEXT, day INTEGER, feed TEXT, first INTEGER, until INTEGER,
            PRIMARY KEY(src,day))""")
        db.execute("DELETE FROM weather_cache WHERE day<?", (start - DAY,))
    cache = {r[0]: tuple(r[1:]) for r in db.execute(
        "SELECT day,feed,first,until FROM weather_cache WHERE src=?", (source,))}
    jobs = []
    for day in range(start // DAY * DAY, end, DAY):
        a, b = max(day, start), min(day + DAY, end)
        feed = "archive" if day < today - 7 * DAY else "recent"
        last_feed, first, until = cache.get(day, (None, None, None))
        if last_feed == feed and first <= a and until >= b:
            continue
        if jobs and jobs[-1][0] == feed and jobs[-1][2] == a:
            jobs[-1] = (feed, jobs[-1][1], b)
        else:
            jobs.append((feed, a, b))
    return reversed(jobs)


async def refresh(history, source, *, now=None):
    """Call hourly. Cache only completed days or the completed part of today."""
    now = int(time.time()) if now is None else int(now)
    end = (now // HOUR + 1) * HOUR
    start = ((now - min(DAYS, 400) * DAY + HOUR - 1) // HOUR) * HOUR
    jobs = _plan(history.db, source, start, end, now // DAY * DAY)
    result = {"written": 0, "missing": 0, "errors": []}
    for feed, a, b in jobs:
        try:
            groups = await _download(feed, a, b)
        except HTTPError as exc:
            result["errors"].append(f"{feed} HTTP {exc.code}")
            if exc.code == 429:
                break
            continue
        except (OSError, HTTPException, KeyError, TypeError, ValueError, AttributeError) as exc:
            result["errors"].append(f"{feed} {type(exc).__name__}")
            continue
        for metric, series in groups.items():
            items = (dict(time=utc(t).isoformat(), value=v) for t, v in series.items())
            result["written"] += history.series(source, metric, items)
            result["missing"] += (b-a)//HOUR - len(series)
            await asyncio.sleep(0)
        complete = set.intersection(*(set(g) for g in groups.values()))
        with history.db:
            for day in range(a // DAY * DAY, b, DAY):
                first, until = max(a, day), min(b, day+DAY)
                if all(t in complete for t in range(first, until, HOUR)):
                    history.db.execute("INSERT OR REPLACE INTO weather_cache VALUES(?,?,?,?,?)",
                                       (source, day, feed, first, until))
    result["status"] = ("partial" if result["errors"] or result["missing"] else
                        "updated" if result["written"] else "cached")
    return result


def match_source(history, data):
    if data.get("source") != "Home" or not data.get("active") or len(data.get("rows", [])) < 3:
        raise ValueError("active Home feed required")
    rows = data["rows"][-3:]
    if not rows[0]["t"] < rows[1]["t"] < rows[2]["t"]:
        raise ValueError("invalid sample times")
    sources = [r[0] for r in history.db.execute(
        "SELECT DISTINCT src FROM polls WHERE src!='Live' AND t=?", (rows[-1]["t"],))]
    matched = [s for s in sources if history.read(s, rows[0]["t"], rows[-1]["t"])[0] == rows]
    if len(matched) != 1:
        raise ValueError("ambiguous Home source")
    return matched[0]


class _LocalOnly(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", required=True)
    parser.parse_args()
    path = ROOT / "tracker.sqlite"
    if not path.is_file():
        raise SystemExit("Local history not found")
    url = f"http://127.0.0.1:18793/data?service=Home&from={int(time.time())-600}"
    try:
        with build_opener(ProxyHandler({}), _LocalOnly()).open(url, timeout=5) as res:
            data = json.load(res)
        history = History(path)
        with closing(history.db):
            source = match_source(history, data)
            result = asyncio.run(refresh(history, source))
            result["hours"] = history.db.execute(
                "SELECT COUNT(DISTINCT t) FROM reports WHERE src=? AND metric LIKE 'weather_%'",
                (source,)).fetchone()[0]
            print(json.dumps(result))
            return int(result["status"] == "partial")
    except (OSError, KeyError, ValueError, TypeError):
        raise SystemExit("Cannot match a single active Home feed. Check the local tracker.")


if __name__ == "__main__":
    raise SystemExit(main())
