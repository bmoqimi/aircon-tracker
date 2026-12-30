"""Offline fixtures only. No account, network or live data required."""
from pathlib import Path
from unittest.mock import patch, Mock
import json
import sqlite3
import tempfile
import unittest

import thermostat as th

# Deliberately anonymous fixtures, NOT a datapoint map for any thermostat.
CFG = {
    "address":"192.168.10.11", "version":3.4, "pipe":True, "independent":True,
    "fields":{
        "power":{"dp":"11"}, "thermostat_mode":{"dp":"12", "map":{"heat":"heating"}},
        "fan":{"dp":"13", "map":{"2":"medium"}}, "room":{"dp":"14","divisor":10},
        "valve":{"dp":"15","map":{"open":True,"shut":False}}
    }
}
DPS = {"11":True,"12":"heat","13":2,"14":213,"15":"open","91":"unused private field"}


class Adapter(unittest.TestCase):
    def test_explicit_target_and_fields(self):
        for address in ("auto","0.0.0.0","127.0.0.1","224.0.0.1","8.8.8.8","device.local",""):
            with self.subTest(address=address), self.assertRaises(ValueError):
                th.validate(dict(CFG,address=address))
        for fields in ({"unknown":{"dp":"1"}},{"target":{"dp":"8"}},
                       {"power":{"dp":"1"},"valve":{"dp":"1"}},
                       {"fan":{"dp":"1","map":{"0":"unverified"}}}):
            with self.assertRaises(ValueError):
                th.validate(dict(CFG,fields=fields))
        with self.assertRaises(ValueError):
            th.validate(dict(CFG,local_key="never put this in config"))
        self.assertFalse(th.validate(CFG).enabled)
        self.assertFalse(th.validate({"pipe":True}).enabled)

    def test_mapping(self):
        row = th.normalize(DPS,CFG["fields"])
        self.assertEqual(row["room"],21.3)
        self.assertTrue(row["valve"])
        self.assertEqual(row["fan"],"medium")
        self.assertIsNone(row["target"])
        self.assertNotIn("private",json.dumps(row))
        unknown = th.normalize({"11":"true","12":"abc","13":8,"14":True,"15":None},CFG["fields"])
        self.assertTrue(all(value is None for value in unknown.values()))

    def test_status_only(self):
        package = Mock()
        device = package.Device.return_value
        device.status.return_value = {"dps":DPS}
        with patch.dict("sys.modules", {"tinytuya":package}), patch("vault.load",return_value=("fixture","fixture")):
            self.assertEqual(th.read_device(CFG),DPS)
            self.assertEqual(package.Device.call_args.kwargs["address"],CFG["address"])
            self.assertEqual([x[0] for x in device.method_calls],["status","close"])

    def test_sensor_times(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"inlet.json"
            path.write_text('{"celsius":26.4,"observed_at":"2026-01-01T10:00:00+01:00"}')
            self.assertEqual(th.read_pipe(path),(26.4,th.epoch("2026-01-01T09:00:00Z")))
            path.write_text('{"celsius":1000,"observed_at":"2026-01-01T10:00:00"}')
            self.assertEqual(th.read_pipe(path),(None,None))

    @patch("thermostat.read_device",return_value=DPS)
    @patch("thermostat.read_pipe",return_value=(25,1000))
    @patch("thermostat.time.time",return_value=1001)
    def test_missing_or_stale_cloud(self,*_):
        study = th.Study(delay=0, enabled=True)
        for plant in ({"mode":"Space heating","frost_active":True,"t":1000,"device_time":"1970-01-01T00:16:40Z"},{},{"mode":"Idle","t":1000},{"mode":"Space heating","t":1000,"device_time":"1970-01-01T00:01:40Z"}):
            with patch("thermostat.read_plant",return_value=plant):
                obs = th.observe(CFG,Path("."))
                self.assertEqual(th.decide(study,obs,{"disabled":False,"override":False},True)[0],"ABSTAIN")
        with patch("thermostat.read_plant",return_value={"mode":"Hot water","t":1000,"device_time":"1970-01-01T00:16:40Z"}):
            obs = th.observe(CFG,Path("."))
            self.assertEqual(th.decide(study,obs,{"disabled":False,"override":False},True)[0],"WOULD_INHIBIT")

    def test_persistent_safety_flags(self):
        with tempfile.TemporaryDirectory() as d, patch.object(th,"DB",Path(d)/"fixture.sqlite"), patch("thermostat.time.time",return_value=1000):
            self.assertIsNone(th.latest())
            study=th.Study(delay=0)
            db=sqlite3.connect(th.DB)
            try:
                th.initialize(db)
                def save(t):
                    row=dict(th.normalize(DPS,CFG["fields"]),t=t,stale_after=105,
                             status="OK",mode="Space heating",inlet=26,inlet_time=t,plant_time=t-100)
                    return th.log_sample(db,row,study,True)["decision"]
                self.assertEqual(save(940),"ABSTAIN")
                th.change(db,"enable")
                self.assertEqual(save(1000),"WOULD_INHIBIT")
                self.assertEqual(th.latest()["saved_fan"],"medium")
                with patch("thermostat.time.time",return_value=1006):
                    self.assertEqual(th.latest()["decision"],"ABSTAIN")
                th.change(db,"override")
                self.assertTrue(th.latest()["override"])
                self.assertEqual(th.latest()["decision"],"ABSTAIN")
                th.change(db,"disable")
                th.change(db,"resume")
                self.assertTrue(th.latest()["disabled"])
                self.assertEqual([x["t"] for x in th.recent(0,1000)],[940,1000])
                with patch("thermostat.time.time",return_value=1200):
                    self.assertTrue(th.latest()["stale"])
                self.assertNotIn("private",json.dumps(th.recent(0,1000)))
            finally:
                db.close()

    def test_passive_observations(self):
        rows = [dict(t=100,power=True,valve=True),
                dict(t=160,power=False,valve=False),
                dict(t=220,power=False,valve=None),
                dict(t=280,power=True,valve=True,fan="off",fan_inhibited=True),
                dict(t=580,power=False,valve=True)]
        result=th.evidence(rows)
        self.assertEqual(result["power_down_edges"],1)
        self.assertEqual(result["valve_signal_fell_at_power_down"],1)
        self.assertEqual(result["power_off_valve_unknown"],1)
        self.assertEqual(result["power_off_valve_on"],1)
        self.assertEqual(result["fan_off_valve_on"],1)
        self.assertEqual(result["inhibit_on_valve_on"],1)
