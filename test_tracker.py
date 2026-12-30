import unittest, asyncio, time, tempfile, json
from unittest.mock import patch, AsyncMock
from pathlib import Path
from datetime import datetime, timezone
from aiohttp.test_utils import TestClient,TestServer
from aiomelcloudhome.models.atw import ATWUnit
from aiomelcloudhome.models.telemetry import TelemetryValue
from history import History, epoch
import tracker, collector

class Storage(unittest.TestCase):
    def test_fixed_address(self):
        self.assertEqual(tracker.HOST,"127.0.0.1:18793")
        self.assertIn("Home.cmd",(tracker.BASE/"Start.cmd").read_text())
        self.assertIn(tracker.HOST,(tracker.BASE/"Home.cmd").read_text())

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"test.sqlite"
            h=History(path)
            t=int(time.time())
            h.add("A",[{"t":t,"mode":"Idle"}]*2)
            h.add("B",[{"t":t,"mode":"Cooling"}])
            h.mark("A",t)
            h.db.close()
            h=History(path)
            try:
                rows,_,marks=h.read("A",0,t)
                self.assertEqual(len(rows),1)
                self.assertEqual(rows[0]["mode"],"Idle")
                self.assertEqual(marks,[t])
                self.assertEqual(h.read("B",0,t)[2],[])
            finally: h.db.close()

    def test_time(self):
        self.assertIsNone(epoch("2026-01-01T10:00:00"))
        self.assertEqual(epoch("2026-01-01T10:00:00+01:00"),epoch("2026-01-01T09:00:00Z"))

    def test_mapping(self):
        u=ATWUnit.model_validate(dict(id="1",name="private-name",settings=[
            dict(name=k,value=v) for k,v in [("OperationMode","Heating"),("DefrostMode","2"),
            ("SetTemperatureZone1","21.5"),("Power","True"),("Other","private-id")]]))
        row=collector.snapshot(u,"Home")
        self.assertEqual(row["mode"],"Space heating")
        self.assertIsNone(row["return_water"])
        self.assertEqual(row["room_target"],21.5)
        self.assertNotIn("private",json.dumps(row))

class Web(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.history=History(":memory:")
        self.h={"Host":tracker.HOST,"Origin":"http://"+tracker.HOST}
        self.c=TestClient(TestServer(tracker.create(self.history,restore=False)))
        await self.c.start_server()

    async def asyncTearDown(self):
        await self.c.close()

    async def test_login(self):
        async def fake(service,pair,db,state,success):
            state.update(src="source",status="OK")
            db.add("source",[dict(t=int(time.time())-1,mode="Hot water",tank=42)])
            success()
            await asyncio.Event().wait()
        url="/login/Home"
        with patch.object(collector,"collect",fake),patch("vault.save") as save:
            self.assertEqual((await self.c.post(url,headers={"Host":tracker.HOST})).status,403)
            self.assertEqual((await self.c.post(url,headers=self.h,data={"password":""})).status,400)
            params=dict(headers=self.h,data={"email":"test@example.org","password":"dummy &+%!"},allow_redirects=False)
            self.assertEqual((await self.c.post(url,**params)).status,303)
            self.assertEqual((await self.c.post(url,**params)).status,409)
            self.assertEqual((await self.c.post("/mark?service=Home",headers=self.h)).status,200)
            result=await (await self.c.get("/data",headers=self.h)).json()
            self.assertEqual(len(result["marks"]),1)
            self.assertNotIn("analysis",result)
            report=await (await self.c.get("/data?analysis=1",headers=self.h)).json()
            self.assertEqual(report["analysis"]["stats"]["dhw_count"],1)
            self.assertEqual(len(report["analysis"]["incidents"]),1)
            self.assertNotIn("thermostat",report)
            self.assertNotIn("dummy",json.dumps(result))
            csv=await (await self.c.get("/history.csv",headers=self.h)).text()
            self.assertIn("cold air",csv)
            self.assertIn("Hot water",csv)
            save.assert_not_called()

    async def test_reports(self):
        client=AsyncMock()
        t=datetime.now(timezone.utc).isoformat()
        client.get_actual_telemetry.return_value=[{"time":t,"value":"34.2"},{"time":t,"value":"nan"}]
        client.get_energy_telemetry.return_value=[TelemetryValue(time=t,value="3.2")]
        state={"reports":{}}
        with patch("collector.asyncio.sleep",new_callable=AsyncMock):
            for first in (True,False):
                await collector.telemetry(client,"test",self.history,"source",state,first)
        points=self.history.read("source",0,int(time.time()))[1]
        self.assertEqual(len(points),4)
        self.assertEqual({p["metric"] for p in points},set(collector.MEASURES))
