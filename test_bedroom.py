import json
from pathlib import Path
import tempfile
import time
import unittest

import bedroom
from history import History

NOW = int(time.time())


def reading(pos, t, v, field="temperature"):
    return dict(metric=f"xiaomi_{pos}_{field}", t=t, value=v)


class Bedroom(unittest.TestCase):
    def setUp(self):
        self.history = History(":memory:")
        self.addCleanup(self.history.db.close)
        self.samples = [
            dict(placement="floor", temperature=20, humidity=46, t=NOW - 90),
            dict(placement="ceiling", temperature=23, humidity=41, t=NOW - 30),
        ]
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "sensors.csv"

    def points(self):
        return self.history.read("A", 0, NOW)[1]

    def test_verified_floor_ceiling_and_repeat(self):
        self.assertEqual(bedroom.store(self.history, "A", self.samples, now=NOW), 4)
        self.assertEqual(bedroom.store(self.history, "A", self.samples, now=NOW), 0)
        points = self.points()
        self.assertEqual({p["metric"] for p in points}, set(bedroom.METRICS))
        unverified = bedroom.analyze(points, now=NOW)
        self.assertIsNone(unverified["delta"])
        self.assertEqual(unverified["pairs"], [])
        self.assertEqual(unverified["latest"]["floor"]["humidity"]["value"], 46)
        result = bedroom.analyze(points, now=NOW, placement_verified=True)
        self.assertEqual(result["delta"], 3)
        self.assertEqual(result["pairs"][0]["ceiling_t"], NOW - 30)
        self.assertEqual(result["pairs"][0]["floor_t"], NOW - 90)
        json.dumps(result, allow_nan=False)

    def test_stale_misaligned_and_incomplete(self):
        points = [reading("ceiling", NOW - 600, 17), reading("floor", NOW - 480, 19)]

        def read(points, now=NOW):
            return bedroom.analyze(points, placement_verified=True, now=now)

        self.assertEqual(read(points)["delta"], -2)
        self.assertIsNone(read(points, NOW + 1)["delta"])
        self.assertEqual(len(read(points, NOW + 1)["pairs"]), 1)
        self.assertIsNone(read(points[:1])["delta"])
        self.assertIsNone(read(points + [reading("floor", NOW - 479, 21)])["delta"])
        self.assertIsNone(
            read([reading("ceiling", NOW + 1, 19), reading("floor", NOW, 20)])["delta"]
        )
        self.assertIsNone(read([reading("ceiling", None, 19), reading("floor", NOW, 20)])["delta"])
        self.assertIsNone(read(points + [reading("ceiling", NOW - 600, 18)])["delta"])
        self.assertIsNone(read(points + [reading("ceiling", NOW - 500, float("nan"))])["delta"])
        with self.assertRaises(ValueError):
            bedroom.analyze(points, max_skew=-1)

    def test_no_reuse_of_slow_sensor(self):
        points = [
            reading("floor", NOW, 19),
            reading("ceiling", NOW - 100, 21),
            reading("ceiling", NOW - 5, 20),
            reading("floor", NOW, 19),
        ]
        x = bedroom.analyze(points, now=NOW, placement_verified=True)
        self.assertEqual(len(x["pairs"]), 1)
        self.assertEqual(x["delta"], 1)
        self.assertEqual(x, bedroom.analyze(reversed(points), now=NOW, placement_verified=True))

    def test_approximate_matches(self):
        readings = [reading("ceiling", NOW-1200, 23), reading("floor", NOW-600, 20)]
        result = bedroom.analyze(readings, now=NOW, placement_verified=True)
        self.assertIsNone(result["delta"])
        self.assertEqual(result["approximate"]["delta"], 3)
        self.assertIsNone(bedroom.analyze(readings, now=NOW+1, placement_verified=True)["approximate"])
        readings.insert(1, dict(metric="xiaomi_placement_verified", t=NOW-800, value=1))
        result = bedroom.analyze(readings, now=NOW, placement_verified=True)
        self.assertIsNone(result["approximate"])
        self.assertFalse(result["approximate_pairs"])

    def test_strict_history_has_priority(self):
        readings = [reading("ceiling", NOW-350, 23), reading("floor", NOW-330, 20),
                    reading("ceiling", NOW-20, 24)]
        result = bedroom.analyze(readings, now=NOW, placement_verified=True)
        self.assertEqual(len(result["pairs"]), 1)
        self.assertFalse(result["approximate_pairs"])

    def test_all_rows_validated_before_store(self):
        for bad in [
            dict(t=NOW + 1),
            dict(t=NOW * 1000),
            dict(t=NOW - (bedroom.DAYS + 1) * 86400),
            dict(t=None),
            dict(t=True),
            dict(humidity=-1),
            dict(humidity=101),
            dict(temperature=True),
            dict(temperature="nan"),
            dict(temperature=float("inf")),
            dict(placement="room"),
            dict(temperature=13),
            dict(time="2026-01-01T10:00:00Z"),
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    bedroom.store(
                        self.history, "A", self.samples + [self.samples[0] | bad], now=NOW
                    )
        self.assertEqual(self.points(), [])
        bedroom.store(self.history, "A", self.samples, now=NOW)
        with self.assertRaises(ValueError):
            bedroom.store(self.history, "A", [self.samples[0] | dict(temperature=17)], now=NOW)
        self.assertEqual(len(self.points()), 4)

    def test_dst_fold_and_unknown_offsets(self):
        self.assertEqual(
            bedroom._time({"time": "2026-10-25T02:30:00+01:00"})
            - bedroom._time({"time": "2026-10-25T02:30:00+02:00"}),
            3600,
        )
        stamp = "2026-10-25T01:30:00"
        for suffix in ("", "-00:00", "+00:65", "+14:01", ".001Z"):
            with self.assertRaises(ValueError):
                bedroom._time({"time": stamp + suffix})
        self.assertEqual(
            bedroom._time({"time": stamp + "Z"}), bedroom._time({"time": stamp + "+0000"})
        )

    def test_csv_must_match_unique_active_feed(self):
        from datetime import datetime, timezone

        when = datetime.fromtimestamp(NOW - 30, timezone.utc).isoformat()
        self.path.write_text("time,placement,temperature,humidity\n" + when + ",floor,19.5,50\n")
        data = dict(
            rows=[dict(t=NOW - i * 60, mode="Idle") for i in [2, 1, 0]], active=True, source="Home"
        )
        self.history.add("A", data["rows"])

        def load(d, now=NOW):
            return bedroom.import_csv(self.history, d, self.path, now=now)

        with self.assertRaises(ValueError):
            load(data | dict(source="Classic"))
        with self.assertRaises(ValueError):
            load(data | dict(active=False))
        with self.assertRaises(ValueError):
            load(data, NOW + 181)
        self.assertEqual(self.points(), [])
        self.assertEqual(load(data), 2)
        self.history.add("B", data["rows"])
        with self.assertRaises(ValueError):
            load(data)
        self.assertEqual(self.history.read("B", 0, NOW)[1], [])

    def test_csv_explicit_file_placement(self):
        self.path.write_text("time,temperature\n2026-01-01T01:00:00Z,20\n")
        self.assertEqual(next(bedroom.read_csv(self.path, "floor"))["placement"], "floor")
        with self.assertRaises(ValueError):
            list(bedroom.read_csv(self.path))
        self.path.write_text("time,placement,humidity\n2026-01-01T01:00:00Z,floor,30\n")
        with self.assertRaises(ValueError):
            list(bedroom.read_csv(self.path, "ceiling"))
        self.path.write_text("time,placement,temperature,temperature\n")
        with self.assertRaises(ValueError):
            list(bedroom.read_csv(self.path))


if __name__ == "__main__":
    unittest.main()
