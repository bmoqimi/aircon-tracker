import json
import unittest

from beca_values import decode


TEMP = {"unit": "℃", "min": -100, "max": 500, "scale": 1}
FAN = {"type": "Enum", "values": {"range": ["low", "auto", "High"]}}


class BecaValues(unittest.TestCase):
    def test_schema_driven(self):
        status = {"switch": False, "temp_current": 234, "temp_set": 25,
                  "mode": "hot", "fan_speed_enum": "High", "valve": True}
        schema = {
            "temp_current": {"type": "Integer", "values": json.dumps(TEMP)},
            "temp_set": {"type": "value", "values": dict(TEMP, scale=0, unit="°C")},
            "switch": {"type": "Boolean", "values": "{}"},
            "mode": {"type": "enum", "values": '{"range":["hot","cold"]}'},
            "fan_speed_enum": FAN, "valve": {"type": "Boolean"},
        }
        self.assertEqual(decode(status, schema), {
            "beca_room": 23.4, "beca_target": 25, "beca_power": 0,
            "beca_mode_hot": 1, "beca_fan_high": 1,
        })

    def test_reject_ambiguous_units_or_range(self):
        for raw, changes in [(True, {}), ("231", {}), (233, {"scale": None}),
                             (233, {"unit": "°F"}), (233, {"unit": ""}),
                             (233, {"scale": False}), (233, {"scale": 0}),
                             (233, {"step": 5}), (233, {"step": 0}),
                             (233, {"max": 200}), (233, {"min": None})]:
            with self.subTest(raw=raw, changes=changes):
                schema = {"temp_current": {"type": "Integer", "values": dict(TEMP, **changes)}}
                self.assertEqual(decode({"temp_current": raw}, schema), {})

    def test_missing_and_malformed(self):
        self.assertEqual(decode(None, {}), {})
        self.assertEqual(decode({"switch": True}, None), {})
        self.assertEqual(decode({"switch": 1}, {"switch": {"type": "Boolean"}}), {})
        for malformed in (None, {}, {"values": "{"}, {"type": [], "values": {}},
                          {"type": "enum", "values": "null"}, {"type": "enum", "values": "{"}):
            self.assertEqual(decode({"mode": "hot", "switch": True},
                                    {"mode": malformed, "switch": {"type": "bool"}}),
                             {"beca_power": 1})

    def test_enum_validation(self):
        self.assertEqual(decode({"windspeed": "low"}, {"windspeed": FAN}), {"beca_fan_low": 1})
        self.assertEqual(decode({"fan_speed": "other"}, {"fan_speed": FAN}), {})
        self.assertEqual(decode({"fan_speed": "auto", "windspeed": "low"},
                                {"fan_speed": FAN, "windspeed": FAN}), {})
        for options in (["High", "high"], ["../other"], ["x" * 33], ["<tag>"]):
            self.assertEqual(decode({"mode": options[0]},
                                    {"mode": {"type": "Enum", "values": {"range": options}}}), {})
