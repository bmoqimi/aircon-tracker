from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

import db_maintenance as m
from history import History


class BackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "backups"
        self.today = date(2026, 12, 30)
        self.copy = self.folder / "tracker-2026-12-30.sqlite"

    def tracker(self):
        history = History(self.root / "tracker.sqlite")
        self.addCleanup(history.db.close)
        return history

    def run_check(self):
        return m.maintain(self.root, today=self.today)

    def test_backup_live_wal_and_deduplicate_daily(self):
        h = self.tracker()
        t = int(time.time())
        self.assertEqual(h.db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(h.db.execute("PRAGMA synchronous").fetchone()[0], 2)
        h.add("secret", [{"t": t}])
        self.assertTrue((self.root / "tracker.sqlite-wal").stat().st_size)
        for name in ("thermostat", "observations"):
            with closing(sqlite3.connect(self.root / (name + ".sqlite"))) as db:
                db.execute("CREATE TABLE samples (t INTEGER)")
        report = self.run_check()
        self.assertNotIn("secret", json.dumps(report))
        self.assertEqual(report["status"], "ok")
        self.assertEqual(set(report["databases"]), set(m.REQUIRED))
        h.add("secret", [{"t": t+1}])
        with patch.object(m, "_copy", side_effect=AssertionError):
            self.assertEqual(report, self.run_check())
        with closing(m._reader(self.copy, immutable=True)) as db:
            self.assertEqual(db.execute("SELECT t FROM polls").fetchall(), [(t,)])
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        self.assertEqual(len(h.read("secret", t, t+1)[0]), 2)

    def test_rolling_retention_preserves_other_files(self):
        self.tracker()
        self.folder.mkdir()
        other = self.folder / "personal.sqlite"
        other.write_bytes(b"keep")
        for i in reversed(range(m.KEEP+2)):
            m.maintain(self.root, today=self.today-timedelta(days=i))
        self.assertEqual(len(list(self.folder.glob("tracker-*.sqlite"))), m.KEEP)
        self.assertTrue(self.copy.is_file())
        self.assertEqual(other.read_bytes(), b"keep")

    def test_bad_snapshot_reported_and_live_db_untouched(self):
        h = self.tracker()
        h.mark("src", 100)
        self.folder.mkdir()
        self.copy.write_bytes(b"corrupt")
        self.assertEqual(self.run_check()["status"], "degraded")
        self.assertEqual(h.read("src", 0, 100)[2], [100])

    def test_failure_does_not_prune_or_create_live_files(self):
        self.assertEqual(self.run_check()["status"], "degraded")
        self.assertEqual(list(self.root.iterdir()), [])
        self.tracker()
        self.folder.mkdir()
        prior = self.folder / "tracker-2026-12-29.sqlite"
        prior.write_bytes(b"prior")
        with patch.object(m, "KEEP", 1), patch.object(m, "_copy", side_effect=OSError("private")):
            result = self.run_check()
        self.assertEqual(result["status"], "degraded")
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(prior.read_bytes(), b"prior")
        self.assertFalse(self.copy.exists())
