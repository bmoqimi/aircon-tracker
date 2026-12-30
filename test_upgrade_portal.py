import unittest
from unittest.mock import Mock, patch

try:
    import upgrade_portal as portal
except ModuleNotFoundError as e:
    if e.name != "psutil":
        raise
    raise unittest.SkipTest("Optional migration dependency unavailable")


class MigrationTests(unittest.TestCase):
    def test_exact_owner(self):
        p = Mock()
        p.username.return_value = portal.psutil.Process().username()
        p.cwd.return_value = str(portal.ROOT)
        p.exe.return_value = str(next(iter(portal.PYTHONS)))
        p.cmdline.return_value = [p.exe(), "-u", "tracker.py"]
        self.assertTrue(portal.matches(p, "tracker.py"))
        p.cmdline.return_value.append("other")
        self.assertFalse(portal.matches(p, "tracker.py"))
        p.cmdline.return_value = [p.exe(), "../tracker.py"]
        self.assertFalse(portal.matches(p, "tracker.py"))
        p.cmdline.return_value = [p.exe(), "tracker.py"]
        p.username.return_value = "other"
        self.assertFalse(portal.matches(p, "tracker.py"))

    @patch.object(portal, "SessionFile")
    @patch.object(portal, "read")
    def test_guard(self, read, store):
        read.return_value = dict(linked=True, storage="")
        with self.assertRaises(portal.Blocked):
            portal.guard_reader(18797)
        read.return_value = dict(signed_in=True, paired=True, busy=True,
                                 storage="Saved for this Windows user.")
        store.return_value.path.is_file.return_value = True
        portal.guard_reader(18794)
        read.return_value["qr"] = True
        with self.assertRaises(portal.Blocked):
            portal.guard_reader(18794)

    def test_migration(self):
        before = {(portal.LOCAL, 18793): 1, ("192.168.1.11", 18793): 2, (portal.LOCAL, 18794): 3}
        after = {(portal.LOCAL, 18793): 5, ("192.168.1.11", 18793): 5}
        with (patch.object(portal, "listeners", side_effect=[before, before, before, after]),
              patch.object(portal, "watcher", return_value=4),
              patch.object(portal, "dashboard", return_value={"services": ["Home"]}),
              patch.object(portal, "unified", side_effect=[False, False, True]),
              patch.object(portal, "guard_reader"),
              patch.object(portal.db_maintenance, "maintain", return_value={"status":"ok"}),
              patch.object(portal.vault, "load", side_effect=[None, ("a", "b")]),
              patch.object(portal.time, "sleep"),
              patch.object(portal.background, "launch") as launch,
              patch.object(portal, "stop") as stop):
            with self.assertRaises(portal.Blocked):
                portal.upgrade()
            stop.assert_not_called()
            portal.upgrade()
            self.assertEqual([x.args[0] for x in stop.call_args_list], [4, 2, 3, 1])
            launch.assert_called_once_with("background.py", "--watch")
