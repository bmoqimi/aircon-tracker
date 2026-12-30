import io
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from history import History
import weather as w


class Schedule(unittest.TestCase):
    def test_clock_hour(self):
        self.assertEqual(w.next_refresh(7200),3600)
        self.assertEqual(w.next_refresh(10799.5),0.5)


def payload(times):
    units = {"time": "unixtime"}
    data = {"time": times}
    for key, (_, unit, _, _) in w.FIELDS.items():
        units[key] = unit
        data[key] = [13.5 for _ in times]
    return {"hourly": data, "hourly_units": units, "utc_offset_seconds": 0}


def fake(feed, a, b):
    return w.parse(payload(list(range(a, b, w.HOUR))), a, b)


class Weather(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.h = History(":memory:")
        self.addCleanup(self.h.db.close)
        self.t = 20000 * w.DAY + 12 * w.HOUR + 90

    def test_strict_filter(self):
        p = payload([0, 3600, 7200, 10800, 14400, 16500, 18000, 21600])
        p["hourly"]["relative_humidity_2m"] = [5, True, 101, None, float("nan"), 14, 0, 80]
        result = w.parse(p, 1, 21600)
        self.assertEqual(result["weather_humidity"], {18000: 0})
        self.assertEqual(len(result["weather_wind"]), 5)
        p["hourly_units"]["precipitation"] = "inch"
        with self.assertRaises(ValueError):
            w.parse(p, 1, 21600)
        with self.assertRaises(ValueError):
            w.parse(dict(payload([0]), utc_offset_seconds=7200), 0, 3600)

    @patch("weather.DAYS", 10)
    @patch("weather._download", side_effect=fake)
    async def test_retention_and_rollover(self, fetch):
        result = await w.refresh(self.h, "unit", now=self.t)
        self.assertEqual(result["written"], 10 * 24 * 5)
        self.assertEqual([x.args[0] for x in fetch.call_args_list], ["recent", "archive"])
        self.assertEqual(len(self.h.read("different", 0, self.t)[1]), 0)
        points = self.h.read("unit", 0, self.t)[1]
        self.assertTrue(all(p["stamp"].endswith("+00:00") for p in points))
        self.assertTrue(all(self.t-10*w.DAY <= p["t"] <= self.t for p in points))
        self.assertEqual((await w.refresh(self.h, "unit", now=self.t))["status"], "cached")
        self.assertEqual(fetch.call_count, 2)
        await w.refresh(self.h, "unit", now=self.t + w.HOUR)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(len(self.h.read("unit", 0, self.t+w.HOUR)[1]), len(points)+5)
        await w.refresh(self.h, "unit", now=self.t + w.DAY)
        self.assertEqual(fetch.call_count, 5)
        self.assertEqual(fetch.call_args.args[0], "archive")
        self.assertEqual(fetch.call_args.args[2] - fetch.call_args.args[1], w.DAY)

    @patch("weather.DAYS", 1)
    async def test_gap_recovery(self):
        def partial(feed, a, b):
            groups = fake(feed, a, b)
            del groups["weather_temperature"][a]
            return groups
        with patch("weather._download", side_effect=partial):
            result = await w.refresh(self.h, "s", now=self.t)
            self.assertEqual(result["missing"], 1)
            self.assertEqual(result["status"], "partial")
        with patch("weather._download", side_effect=fake) as fetch:
            result = await w.refresh(self.h, "s", now=self.t)
            self.assertEqual(result["missing"], 0)
            self.assertEqual(fetch.call_args.args[2], self.t // w.DAY * w.DAY)
            self.assertEqual(len(self.h.read("s", 0, self.t)[1]), 120)

    @patch("weather.asyncio.sleep")
    @patch("weather._fetch", side_effect=URLError("timeout"))
    async def test_retry_limit(self, fetch, delay):
        with self.assertRaises(URLError):
            await w._download("recent", 0, 1)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual([x.args[0] for x in delay.call_args_list], [2, 4])

    async def test_rate_limit(self):
        error = HTTPError("https://example.invalid", 429, "slow down", {}, io.BytesIO())
        with patch("weather._fetch", side_effect=error) as fetch:
            status = await w.refresh(self.h, "unit", now=self.t)
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(status["errors"], ["recent HTTP 429"])
            self.assertEqual(status["written"], 0)

    def test_active_source_boundary(self):
        rows = [dict(t=i, mode="Idle") for i in range(1, 4)]
        self.h.clean_at = 2**40
        self.h.add("Home1", rows)
        self.h.add("Live", rows)
        data = dict(source="Home", active=True, rows=rows)
        self.assertEqual(w.match_source(self.h, data), "Home1")
        for changed in (dict(active=False), dict(source="Classic"), dict(rows=rows[:2])):
            with self.assertRaises(ValueError):
                w.match_source(self.h, dict(data, **changed))
        self.h.add("Home2", rows)
        with self.assertRaises(ValueError):
            w.match_source(self.h, data)
