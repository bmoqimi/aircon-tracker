"""Synthetic fixtures only. No account, meter, network or filesystem dependency."""
import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiomelcloudhome.exceptions import MelCloudHomeConnectionError
from aiomelcloudhome.models.atw import ATWUnit
from history import History
from collector import snapshot, telemetry
from telemetry import WATER, ENERGY, parse_report, report_time, windows, http_status, diagnostic

UTC = timezone.utc


class Reports(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 12, 29, 23, tzinfo=UTC)
        self.end = self.start + timedelta(hours=9)

    def test_water_excludes_echo_and_unverified_hardware(self):
        response = [{"To": "2026-12-30T08:30:00", "Datasets": [
            {"id": "flow_temperature", "data": [
                {"x": "2026-12-30T08:00:00", "y": 32.5},
                {"x": "2026-12-30T08:00:00", "y": 32.5},
                {"x": "2026-12-30T08:30:00", "y": 32.5},
                {"x": "2026-12-30T09:00:00", "y": 99}]},
            {"ID": "RETURN_TEMPERATURE", "Data": [
                {"X": "2026-12-30T08:00:00", "Y": "29.0"},
                {"x": "2026-12-30T08:03:00", "y": "NaN"},
                {"x": "2026-12-30T08:04:00", "y": None}]},
            {"id": "flow_temperature_zone1", "data": [{"x":"2026-12-30T08:00:00","y":25}]},
            {"id": "flow_temperature_boiler", "data": [{"x":"2026-12-30T08:00:00","y":25}]},
            {"id": "private-id", "data": [{"x":"2026-12-30T08:00:00","y":1}]}
        ]}]
        values = parse_report(response, WATER, self.start, self.end)
        self.assertEqual(set(values), {"flow_temperature","return_temperature"})
        self.assertEqual(values["flow_temperature"],[{"time":"2026-12-30T07:00:00+00:00","value":32.5}])
        self.assertEqual(values["return_temperature"][0]["value"],29)
        self.assertIn("flow_temperature_zone1",parse_report(response,WATER,self.start,self.end,zone2=True))
        self.assertNotIn("private",json.dumps(values))

    def test_energy_labels_and_missing_buckets(self):
        response = [{"datasets":[
            {"id":"interval_energy_consumed","data":[{"x":"2026-12-30T01:00:00","y":0.132}]},
            {"id":"interval_energy_produced","data":[{"x":"2026-12-30T01:00:00","y":0.7}]},
            {"id":"outside_temperature","data":[{"x":"2026-12-30T01:00:00","y":13}]}]}]
        values = parse_report(response, ENERGY, self.start, self.end)
        self.assertEqual(set(values), {"energy_consumed","energy_produced"})
        self.assertEqual(values["energy_consumed"],[{"time":"2026-12-30T00:00:00+00:00","value":0.132}])
        self.assertEqual(values["energy_produced"][0]["value"],0.7)

    def test_dst_and_offset(self):
        self.assertIsNone(report_time("2026-10-25T02:25:14"))
        self.assertIsNone(report_time("2026-03-29T02:25:14"))
        self.assertEqual(report_time("2026-10-25T02:25:14+02:00"),datetime(2026,10,25,0,25,14,tzinfo=UTC))
        self.assertEqual(report_time("2026-07-14T14:00:00"),datetime(2026,7,14,12,tzinfo=UTC))
        for month,day,hours in ((3,29,23),(10,25,25)):
            _,start,end = windows(datetime(2026,month,day,10,tzinfo=UTC))[1]
            self.assertEqual(end-start,timedelta(hours=hours))

    def test_context_discovery_and_utc(self):
        unit = ATWUnit.model_validate({"id":"private-id","givenDisplayName":"private-user",
            "capabilities":{"hasZone2":False,"minSetTankTemperature":40},
            "frostProtection":{"zone1Active":True,"enabled":True},
            "settings":[{"name":"OperationMode","value":"Stop"},
                        {"name":"CompressorFrequency","value":"41.5"},
                        {"name":"IndoorHumidity","value":"private-id"},
                        {"name":"OutdoorHumidity","value":"101"}]})
        row = snapshot(unit,"Home")
        self.assertEqual(row["min_set_tank_temperature"],40)
        self.assertIs(row["frost_zone1_active"],True)
        self.assertEqual(row["hz"],41.5)
        self.assertNotIn("private",json.dumps(row))
        self.assertNotIn("humidity",row)
        self.assertNotIn("device_time",row)
        classic = SimpleNamespace(status="heat_zones",
            units=[{"model_number":"ABC-123","serial_number":"private-id"}],
            get_state_prop={"LastCommunication":"2026-12-30T08:00:00.123","HasError":False}.get,
            get_device_prop={"FlowTemperature":39}.get)
        row = snapshot(classic,"Classic")
        self.assertEqual(row["device_time"],"2026-12-30T08:00:00.123000+00:00")
        self.assertEqual(row["flow"],39)
        self.assertIs(row["error"],False)
        self.assertNotIn("private",json.dumps(row))

    def test_bool_numbers_and_zone_fallback(self):
        unit=SimpleNamespace(operation_mode="Heating",has_zone2=True,
            settings={k:True for k in ("CompressorFrequency","OutdoorHumidity","ConsumedEnergy",
                "ProducedEnergy","TankWaterTemperature","SetTemperatureZone1","Power")})
        row=snapshot(unit,"Home")
        self.assertIs(row["power"],True)
        self.assertIs(row["has_zone2"],True)
        self.assertIsNone(row["tank"])
        for k in ("consumed","produced","hz","humidity","room_target"):
            self.assertNotIn(k,row)
        unit.capabilities=SimpleNamespace(has_zone2=False,model_dump=lambda:{"has_zone2":False})
        self.assertIs(snapshot(unit,"Home")["has_zone2"],False)

    def test_no_unknown_units(self):
        with self.assertRaises(ValueError):
            parse_report([{"datasets":[{"id":"unknown"}]}],WATER,self.start,self.end)
        self.assertEqual(parse_report([],WATER,self.start,self.end),{})


class Client:
    async def _request(self, path, *, method, params):
        self.calls.append((path,method,params))
        if self.failure:
            raise self.failure
        return []

    def __init__(self, failure=None):
        self.calls=[]
        self.failure=failure


class Schedule(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.db=History(":memory:")
        self.addCleanup(self.db.db.close)
        self.state={"reports":{}}

    async def test_report_transport(self):
        client=Client()
        with patch("telemetry.asyncio.sleep",new_callable=AsyncMock):
            await telemetry(client,"id",self.db,"src",self.state,True)
            self.assertIn(len(client.calls),(3,4))  # Exactly midnight lacks today's water window.
            self.assertTrue(all(c[1]=="GET" and c[2]["from"].endswith(".0000000Z") for c in client.calls))
            self.assertEqual({c[0] for c in client.calls},{"/report/v1/combined-energy","/report/v1/internaltemperatures"})
            self.assertNotIn("private",json.dumps(self.state["reports"]))

    async def test_energy_interval_does_not_slide_when_skipped(self):
        client=Client()
        with patch("telemetry.asyncio.sleep",new_callable=AsyncMock):
            for clock in (100,400,700,1000,1300,1600,1900):
                with patch("telemetry.time.monotonic",return_value=clock):
                    await telemetry(client,"id",self.db,"src",self.state,clock==100)
        self.assertEqual(len([c for c in client.calls if c[0].endswith("combined-energy")]),3)

    async def test_wrapped_rate_limit(self):
        wrapped=MelCloudHomeConnectionError("private-api-url")
        root=Exception("private-account")
        root.status=429
        wrapped.__cause__=root
        self.assertEqual(http_status(wrapped),429)
        self.assertEqual(diagnostic(wrapped),"HTTP 429")
        client=Client(wrapped)
        with patch("telemetry.asyncio.sleep",new_callable=AsyncMock):
            await telemetry(client,"id",self.db,"src",self.state,True)
            await telemetry(client,"id",self.db,"src",self.state,False)
        self.assertEqual(len(client.calls),1)
        self.assertNotIn("private",json.dumps(self.state["reports"]))
        self.assertIn("HTTP 429",json.dumps(self.state["reports"]))

    async def test_report_only_import(self):
        from telemetry import import_once, source_key
        client=Client()
        unit=SimpleNamespace(id="private-unit",capabilities=None)
        client.get_context=AsyncMock(return_value=SimpleNamespace(buildings=[SimpleNamespace(air_to_water_units=[unit])]))
        missing=await import_once(client,"user@example.org",self.db)
        self.assertIn("No matching",missing["source"])
        self.assertEqual(client.calls,[])
        src=source_key("Home","User@example.org",unit.id)
        self.db.add(src,[dict(t=int(datetime.now(UTC).timestamp()),mode="Idle")])
        with patch("telemetry.asyncio.sleep",new_callable=AsyncMock):
            result=await import_once(client,"user@example.org",self.db)
        self.assertNotIn("private",json.dumps(result))
        self.assertTrue(client.calls)
        self.assertEqual(self.db.db.execute("SELECT COUNT(*) FROM polls").fetchone()[0],1)

    async def test_unavailable_vault(self):
        from telemetry import run_once
        with patch("vault.load",side_effect=PermissionError("private")),patch("builtins.print") as output,patch("logging.disable"):
            self.assertEqual(await run_once(),2)
            self.assertNotIn("private",str(output.call_args))
