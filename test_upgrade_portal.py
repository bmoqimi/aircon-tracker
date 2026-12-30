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

    def test_absolute_script_and_bare_python(self):
        p = Mock()
        p.username.return_value = portal.psutil.Process().username()
        p.cwd.return_value = str(portal.ROOT.parent)
        p.exe.return_value = str(next(iter(portal.PYTHONS)))
        p.cmdline.return_value = ["pythonw.exe", "-B", str(portal.ROOT / "smartlife.py")]
        self.assertTrue(portal.matches(p, "smartlife.py"))
        p.cmdline.return_value = ["pythonw.exe", "smartlife.py"]
        self.assertFalse(portal.matches(p, "smartlife.py"))
        p.cmdline.return_value = ["pythonw.exe", "-c", str(portal.ROOT / "smartlife.py")]
        self.assertFalse(portal.matches(p, "smartlife.py"))

    def test_real_image_with_missing_drive(self):
        p = portal.psutil.Process()
        with patch.object(p, "exe", return_value=r"\missing\python.exe"):
            self.assertIn(portal.process_image(p), portal.PYTHONS)

    def test_blocked_owner_redacts_arguments(self):
        conn = Mock(pid=321,status=portal.psutil.CONN_LISTEN)
        from collections import namedtuple
        conn.laddr = namedtuple("Address", "ip port")(portal.LOCAL,18797)
        with patch.object(portal.psutil,"net_connections",return_value=[conn]), \
                patch.object(portal.psutil,"Process") as process:
            p=process.return_value
            p.pid=321
            p.username.return_value="test"
            p.cwd.return_value=str(portal.ROOT)
            p.exe.return_value=str(next(iter(portal.PYTHONS)))
            p.cmdline.return_value=[p.exe(),"smartlife.py","sensitive"]
            with self.assertRaisesRegex(portal.Blocked,"18797.*unexpected script arguments") as caught:
                portal.listeners()
            self.assertNotIn("sensitive",str(caught.exception))
            p.terminate.assert_not_called()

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
