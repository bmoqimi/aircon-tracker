from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from history import History
from events import analyze, HEAT, DHW
from event_worker import refresh


class EventWorker(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.sqlite"
        self.hist = History(self.path)
        self.addCleanup(self.hist.db.close)
        self.t = int(time.time()) - 24000

    def rows(self, modes, offset=0):
        return [dict(t=self.t + (offset + i) * 60, mode=m) for i, m in enumerate(modes)]

    def stored(self, src="A"):
        return [
            json.loads(r[0])
            for r in self.hist.db.execute(
                "SELECT payload FROM derived_events WHERE src=? ORDER BY start,kind", (src,)
            )
        ]

    def compare(self, src="A"):
        a = analyze(*self.hist.read(src, self.t - 86400, self.t + 86400))
        actual = self.stored(src)
        expected = sorted(
            a["events"] + a["incidents"] + a["candidates"] + a["mode_reports"],
            key=lambda e: (e.get("t", e.get("start")), e.get("kind", "Cold air")),
        )
        self.assertEqual(actual, expected)

    def test_partial_refresh_open_events_and_markers(self):
        self.hist.add("A", self.rows([HEAT, DHW, HEAT, HEAT, "Idle", "Idle", HEAT, DHW]))
        self.hist.add("B", self.rows(["Idle"]))
        self.hist.mark("A", self.t + 60)
        self.assertEqual(refresh(self.path)["updated"], 2)
        self.assertEqual(refresh(self.path)["updated"], 0)
        self.hist.add("A", self.rows([DHW, HEAT, "Idle", HEAT], 8))
        with patch("event_worker.analyze", wraps=analyze) as call:
            self.assertEqual(refresh(self.path)["updated"], 1)
            call.assert_called_once()
        self.compare()
        self.compare("B")
        self.hist.mark("A", self.t + 100)
        self.assertEqual(refresh(self.path)["updated"], 1)
        self.compare()
        self.assertEqual(refresh(self.path, force=True)["updated"], 2)
        self.compare()

    def test_late_reports_and_retention(self):
        series = self.rows([HEAT] * 25 + [DHW, HEAT, HEAT, "Idle"] * 5)
        self.hist.add("A", series)
        stamp = datetime.fromtimestamp(self.t + 60, timezone.utc).isoformat()
        for v in (32, 36):
            self.hist.series("A", "flow_temperature", [dict(time=stamp, value=v)])
            self.assertEqual(refresh(self.path)["updated"], 1)
            self.compare()
        with self.hist.db:
            self.hist.db.execute("DELETE FROM polls WHERE t<?", (self.t + 1650,))
        refresh(self.path)
        self.compare()
        with self.hist.db:
            self.hist.db.execute("DELETE FROM polls")
            self.hist.db.execute("DELETE FROM reports")
        self.assertEqual(refresh(self.path)["events"], 0)
        self.compare()

    def test_compressor_crossing_boundary(self):
        rows = self.rows([HEAT] * 15 + [DHW] * 3 + [HEAT] * 12 + [DHW] * 3 + [HEAT] * 4)
        for i, r in enumerate(rows):
            r["hz"] = 30 if 20 < i < 36 else 0
        self.hist.add("A", rows[:34])
        refresh(self.path)
        self.hist.add("A", rows[34:])
        refresh(self.path)
        self.compare()

    def test_late_context_revises_preceding_interruption(self):
        rows = self.rows([HEAT, DHW, HEAT, HEAT, "Idle"] * 12)
        self.hist.add("A", rows)
        t = self.t + 60 * 48
        self.hist.mark("A", t)

        def stamp(epoch):
            return datetime.fromtimestamp(epoch, timezone.utc).isoformat()

        self.hist.series("A", "error_code_E4", [dict(time=stamp(self.t), value=1)])
        self.hist.series("A", "weather_humidity", [dict(time=stamp(self.t), value=77)])
        refresh(self.path)
        self.hist.series("A", "error_code_C3", [dict(time=stamp(t + 530), value=1)])
        refresh(self.path)
        self.compare()
        mark = next(r for r in self.stored() if r.get("source") == "manual")
        self.assertEqual(mark["errors"][0]["codes"], ["C3"])
        self.assertEqual(mark["weather"]["humidity"], 77)

    def test_no_database_created_if_not_installed(self):
        unknown = self.path.with_name("absent.sqlite")
        self.assertEqual(refresh(unknown)["sources"], 0)
        self.assertFalse(unknown.exists())

    def test_error_does_not_replace_materialized_data(self):
        self.hist.add("A", self.rows([HEAT]))
        refresh(self.path)
        saved = self.stored()
        self.hist.add("A", self.rows([DHW], 1))
        with patch("event_worker.analyze", side_effect=ValueError("test")):
            with self.assertRaises(ValueError):
                refresh(self.path)
        self.assertEqual(self.stored(), saved)
        self.assertEqual(refresh(self.path)["updated"], 1)
        self.compare()
