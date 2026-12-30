from datetime import datetime
import unittest

from room_schedule import evaluate


def epoch(text):
    return int(datetime.fromisoformat(text).timestamp())


class RoomSchedule(unittest.TestCase):
    monday = epoch("2026-12-28T07:30:00+01:00")
    week = [dict(days=[0, 1], time="07:30", target=21.5),
            dict(days=[6], time="22:00", target=18)]

    def test_rollover_exact_boundary_and_room_isolation(self):
        schedules = {"bedroom": self.week, "office": [self.week[1]]}
        before = evaluate(schedules, {}, now=self.monday-1)
        self.assertEqual(before["bedroom"]["target"], 18)
        readings = {room: dict(t=self.monday, value=20) for room in ("bedroom", "office", "hall")}
        result = evaluate(schedules, readings, now=self.monday)
        self.assertEqual(result["bedroom"]["delta"], 1.5)
        self.assertEqual(result["office"]["delta"], -2)
        self.assertEqual(result["hall"], dict(target=None, temperature=20, delta=None, status="unscheduled"))
        self.assertEqual(evaluate({}, {}, now=self.monday), {})

    def test_unavailable_measurements_suppress_deltas(self):
        for sample, status in [(None, "missing"), (dict(t=self.monday-601, value=20), "stale"),
                               (dict(t=self.monday+1, value=20), "invalid"),
                               (dict(t=self.monday, value=False), "invalid")]:
            with self.subTest(sample=sample):
                result = evaluate({"a": self.week}, {"a": sample}, now=self.monday)["a"]
                self.assertEqual(result, dict(target=21.5, temperature=None, delta=None, status=status))

    def test_madrid_clock_changes(self):
        schedule = {"a": [dict(days=[6], time="02:30", target=22), self.week[1]]}
        for stamp, expected in [("2026-03-29T01:59:00+01:00", 18), ("2026-03-29T03:00:00+02:00", 22),
                                ("2026-10-25T02:10:00+02:00", 18), ("2026-10-25T02:10:00+01:00", 22)]:
            self.assertEqual(evaluate(schedule, {}, now=epoch(stamp))["a"]["target"], expected)

    def test_invalid_schedules(self):
        for invalid in [dict(days=[]), dict(days=[True]), dict(days=[7]), dict(time="24:00"),
                        dict(time="7:30"), dict(target=float("nan")), dict(target=True),
                        dict(power=True), dict(days=[1, 1])]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                evaluate({"a": [dict(self.week[0], **invalid)]}, {}, now=self.monday)
        with self.assertRaises(ValueError):
            evaluate({"a": self.week*2}, {}, now=self.monday)
