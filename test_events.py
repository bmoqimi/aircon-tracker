import copy
from datetime import datetime, timezone
import json
import sqlite3
import unittest

from events import analyze, persist, PAUSE, RECOVERY, HEAT, DHW, POSSIBLE, REPORTED, CONFIRMED

BASE = int(datetime(2026, 1, 1, 12, tzinfo=timezone.utc).timestamp())


def row(i, mode=HEAT, **values):
    return dict(t=BASE + i * 60, mode=mode, **values)


def stamp(i):
    return datetime.fromtimestamp(BASE + 60 * i, timezone.utc).isoformat()


class Evidence(unittest.TestCase):
    def test_hot_water_interrupts_and_recovers(self):
        rows = [
            row(0, flow=38),
            row(1, DHW, tank=41),
            row(2, DHW, tank=42),
            row(3, flow=36),
            row(4),
        ]
        a = analyze(rows, [], [BASE + 80])
        event = next(e for e in a["events"] if e["kind"] == PAUSE)
        self.assertEqual(event["before"]["flow"], 38)
        self.assertEqual(event["during"]["tank"], 41.5)
        self.assertEqual(event["after"]["flow"], 36)
        self.assertEqual(event["recovery_s"], 120)
        self.assertEqual(a["stats"]["interruption_s"], 120)
        self.assertEqual(a["stats"]["availability_pct"], 50)
        self.assertEqual(a["stats"]["average_dhw_s"], 120)
        self.assertEqual(a["incidents"][0]["cause"], DHW)
        self.assertIn(RECOVERY, [e["kind"] for e in a["events"]])

    def test_gaps_unknown_cooling_and_idle(self):
        for mode in ("Cooling", "Unknown"):
            a = analyze([row(0), row(1, DHW), row(2, mode), row(3)], [], [])
            self.assertEqual(a["stats"]["interruption_count"], 0)
            self.assertIsNone(a["events"][1]["recovery_s"])
        a = analyze([row(0), row(1, DHW), row(5)], [], [BASE + 220])
        self.assertEqual(a["coverage"]["gaps"], 1)
        self.assertEqual(a["stats"]["observed_s"], 60)
        self.assertIsNone(a["stats"]["max_interruption_s"])
        self.assertEqual(a["incidents"][0]["cause"], "Unknown")
        self.assertIsNone(
            analyze([row(0, "Idle"), row(1, "Idle")], [], [])["stats"]["availability_pct"]
        )

    def test_unknown_stale_repeated_and_out_of_order_device_times(self):
        a = analyze(
            [
                row(0, device_time=stamp(0)),
                row(1, device_time=stamp(0)),
                row(2, device_time=stamp(0)),
                row(3, device_time=stamp(5)),
                row(4),
            ],
            [],
            [],
        )
        self.assertEqual(a["coverage"]["stale"], 2)
        self.assertEqual(a["coverage"]["repeated"], 1)
        self.assertEqual(a["coverage"]["unstamped"], 1)
        self.assertEqual(a["coverage"]["usable"], 2)
        self.assertEqual(a["stats"]["observed_s"], 0)

    def test_protection_and_flags(self):
        a = analyze(
            [
                row(0, flag=2),
                row(1, "Freeze protection", flag=2),
                row(2, "Legionella"),
                row(3, REPORTED),
                row(4),
                row(5, defrost_confirmed=True),
            ],
            [],
            [],
        )
        self.assertEqual(a["stats"]["possible_defrost_count"], 0)
        self.assertEqual(a["stats"]["defrost_count"], 2)
        self.assertEqual(a["stats"]["confirmed_defrost_count"], 1)
        self.assertTrue(
            {"Freeze protection", "Legionella", REPORTED, CONFIRMED}
            <= {e["kind"] for e in a["events"]}
        )

    def test_confirmation_does_not_double_count(self):
        a = analyze([row(0, REPORTED), row(1, defrost_confirmed=True), row(2, REPORTED)], [], [])
        self.assertEqual(a["stats"]["defrost_count"], 1)
        self.assertEqual(a["stats"]["confirmed_defrost_count"], 1)

    def test_candidate_context(self):
        a = analyze(
            [
                row(0),
                row(1, DHW, tank=34, target=45),
                row(2),
                row(3, DHW, tank=40, target=45),
                row(4),
            ],
            [],
            [],
        )
        self.assertEqual(a["stats"]["dhw_mean_start_deficit_c"], 8)
        self.assertEqual(a["stats"]["dhw_restart_under_60min"], 1)

    def test_report_dip_with_no_future_fill(self):
        rows = [row(0, flow=39), row(1, return_water=32), row(2, return_water=32), row(3, flow=37)]
        original = copy.deepcopy(rows)
        points = [dict(t=BASE + 60 * i, value=27, metric="flow_temperature") for i in [1, 2]]
        a = analyze(rows, points, [BASE + 125])
        self.assertEqual(a["coverage"]["report_matches"], 2)
        self.assertEqual(a["stats"]["possible_defrost_count"], 1)
        self.assertEqual(a["incidents"][0]["cause"], POSSIBLE)
        self.assertEqual(rows, original)
        points[0]["t"] = None
        points[1]["t"] += 1
        self.assertEqual(analyze(rows, points, [])["coverage"]["report_matches"], 0)

    def test_madrid_midnight(self):
        t = int(datetime(2026, 1, 1, 22, 59, 30, tzinfo=timezone.utc).timestamp())
        a = analyze([dict(t=t, mode=HEAT), dict(t=t + 60, mode=HEAT)], [], [])
        self.assertEqual([d["date"] for d in a["daily"]], ["2026-01-01", "2026-01-02"])
        self.assertEqual([d["heating_s"] for d in a["daily"]], [30, 30])

    def test_compressor_observations(self):
        a = analyze([row(i, hz=40 if i % 10 else 0) for i in range(61)], [], [])
        self.assertEqual(a["stats"]["compressor_cycles_per_hour"], 6)
        b = analyze([row(i, compressor=3) for i in range(61)], [], [])
        self.assertIsNone(b["stats"]["compressor_cycles_per_hour"])

    def test_correlation(self):
        rows = []
        for d in range(5):
            for i in range(61):
                rows.append(
                    row(d * 1440 + i, DHW if i % 2 == 1 and i <= d * 2 else HEAT, outdoor=10 + d)
                )
        self.assertIsNone(analyze(rows[:-1], [], [])["stats"]["outdoor_correlation"])
        a = analyze(rows, [], [])
        self.assertEqual(a["stats"]["outdoor_correlation"], 1)
        self.assertIsNone(a["stats"]["humidity_correlation"])
        json.dumps(a, allow_nan=False)

    def test_marker_evidence_bounds_and_error_dedup(self):
        points = [
            dict(metric=k, t=BASE + t, value=v)
            for k, t, v in [
                ("flow_temperature", -601, 10),
                ("flow_temperature", -60, 31),
                ("flow_temperature", 60, 24),
                ("flow_temperature", 601, 75),
                ("return_temperature", 5, 26),
                ("weather_temperature", -3599, 9),
                ("weather_humidity", -3599, 88),
                ("weather_precipitation", -3599, 0.3),
                ("weather_wind", -3599, 11),
                ("weather_dew_point", -3599, 6.1),
                ("weather_temperature", 1, 14),
                ("error_event", -600, 2),
                ("error_code_E4", -600, 1),
                ("error_code_E4", -600, 1),
                ("error_code_B3", 600, 1),
                ("error_code_unsafe/value", 500, 1),
                ("error_event", 601, 1),
            ]
        ]
        a = analyze([row(0)], points, [BASE])
        i = a["incidents"][0]
        self.assertEqual(i["weather"]["temperature"], 9)
        self.assertEqual(i["weather"]["wind"], 11)
        self.assertEqual(i["weather"]["humidity"], 88)
        self.assertEqual(
            i["errors"],
            [
                dict(t=BASE - 600, count=2, codes=["E4"]),
                dict(t=BASE + 600, count=None, codes=["B3"]),
            ],
        )
        self.assertEqual(i["water"]["flow"]["min"], 24)
        self.assertEqual(i["water"]["flow"]["max"], 31)
        self.assertEqual(i["water"]["flow"]["before"], 31)
        self.assertEqual(i["water"]["flow"]["after"], 24)
        self.assertEqual(i["cause"], "Unknown")
        self.assertEqual(a["daily"][0]["humidity"], 88)
        self.assertEqual(a["daily"][0]["outdoor"], 9)
        self.assertEqual(a["candidates"], [])
        json.dumps(a, allow_nan=False)

    def test_interruptions_are_not_claimed_as_cold_air(self):
        rows = [row(0), row(1, DHW, flow=25), row(2, DHW), row(3)]
        candidate = analyze(rows, [dict(t=BASE - 3600, metric="weather_temperature", value=6)], [])
        self.assertEqual(candidate["stats"]["candidate_count"], 1)
        self.assertEqual(candidate["incidents"], [])
        c = candidate["candidates"][0]
        self.assertEqual(c["weather"], {})
        self.assertFalse(c["cold_air_observed"])
        self.assertEqual(c["cause"], DHW)
        self.assertEqual(c["recovery_s"], 120)
        self.assertTrue(any("28 °C" in e for e in c["evidence"]))

    def test_contiguous_low_flow_only(self):
        a = analyze(
            [
                row(0, flow=27),
                row(1, flow=25),
                row(2, flow=24),
                row(3, flow=31),
                row(4, flow=26),
                row(9, flow=24),
                row(10, "Cooling", flow=14),
            ],
            [],
            [],
        )
        self.assertEqual(len(a["candidates"]), 1)
        self.assertEqual(a["candidates"][0]["end"], BASE + 120)
        self.assertEqual(a["stats"]["interruption_count"], 0)
        self.assertEqual(a["incidents"], [])

    def test_sparse_mode_history_never_generates_polls(self):
        points = [
            dict(metric="mode_" + mode, t=BASE + t, value=1)
            for mode, t in [
                ("space_heating", 0),
                ("hot_water", 60),
                ("space_heating", 120),
                ("cooling", 180),
                ("space_heating", 240),
                ("idle", 900),
            ]
        ]
        a = analyze([], points, [BASE + 90])
        self.assertEqual(a["coverage"]["polls"], 0)
        self.assertEqual(a["stats"]["observed_s"], 0)
        self.assertEqual(len(a["mode_reports"]), 6)
        self.assertEqual(len(a["candidates"]), 1)
        self.assertEqual(a["incidents"][0]["cause"], "Unknown")
        self.assertEqual(a["incidents"][0]["mode_reports"][1]["mode"], DHW)
        self.assertEqual(analyze([row(1)], points, [])["candidates"], [])

    def test_persistence_isolated_and_idempotent(self):
        db = sqlite3.connect(":memory:")
        try:
            persist(db, "A", [row(0)], [], [BASE])
            persist(db, "B", [row(0)], [], [])
            for _ in range(2):
                persist(db, "A", [row(0), row(1)], [], [BASE])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM derived_events").fetchone()[0], 3)
            persist(db, "A", [], [], [])
            self.assertEqual(db.execute("SELECT src FROM derived_events").fetchall(), [("B",)])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
