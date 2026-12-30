"""Offline ATW history tests. Supply synthetic responses and a temporary database."""
import asyncio
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import backfill as bf
from history import History
from telemetry import COMFORT, WATER, ENERGY, UTC, parse_report, source_key


class Clock(datetime):
    instant = datetime(2026,12,30,11,45,tzinfo=UTC)

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz)


class Parse(unittest.TestCase):
    def test_primary_zone_and_setpoints(self):
        def series(metric,n):
            return {"id":metric,"data":[{"x":"2026-12-30T08:13:11","y":n}]}
        start=Clock.instant-timedelta(hours=8)
        water=[{"datasets":[series("flow_temperature_zone1",40),series("return_temperature_zone1",35),
                            series("set_tank_water_temperature",44),series("flow_temperature_zone2",42)]}]
        result=parse_report(water,WATER,start,Clock.instant)
        self.assertEqual(set(result),{"flow_temperature_zone1","return_temperature_zone1","set_tank_water_temperature"})
        comfort=[{"datasets":[series("room_temperature_zone1",22),series("set_temperature_zone1",21),
                              series("room_temperature_zone2",20),series("outside_temperature",13)]}]
        result=parse_report(comfort,COMFORT,start,Clock.instant)
        self.assertEqual(set(result),{"room_temperature","room_target","outdoor_temperature"})
        self.assertEqual(result["room_temperature"][0],{"time":"2026-12-30T07:13:11+00:00","value":22})

    def test_modes_no_fake_samples(self):
        data={"operationModeData":[{"deviceId":"private","values":[
            {"time":"2026-12-30T08:00:00Z","mode":"HotWater"},
            {"time":"2026-12-30T08:00:00Z","mode":"HotWater"},
            {"time":"2026-12-30T08:30:00","mode":"Heating"},
            {"time":"2026-12-30T08:45:00Z","mode":4},
            {"time":"2026-12-30T08:46:00Z","mode":"unknown"},
            {"time":"2026-12-30T21:59:00Z","mode":"Heat"}]},
            {"deviceId":"other","values":[{"time":"2026-12-30T08:47:00Z","mode":"Stop"}]}]}
        def parse():
            return bf.mode_points(data,"private",Clock.instant-timedelta(hours=8),Clock.instant)
        with patch.dict("os.environ",{"ECODAN_MODE_TIMEZONE":""}):
            values=parse()
            self.assertEqual(set(values),{"mode_hot_water","mode_space_heating"})
            self.assertEqual(values["mode_hot_water"],[{"time":"2026-12-30T08:00:00+00:00","value":1}])
            self.assertEqual(values["mode_space_heating"][0]["time"],"2026-12-30T08:30:00")
        with patch.dict("os.environ",{"ECODAN_MODE_TIMEZONE":"Europe/Madrid"}):
            self.assertEqual(parse()["mode_space_heating"][0]["time"],"2026-12-30T07:30:00+00:00")


class Backfill(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"test.sqlite"
        self.hist=History(self.path)
        self.addCleanup(lambda:self.hist.db.close())
        self.state={"_backfill_days":2}
        self.client=SimpleNamespace(_request=AsyncMock(return_value=[]))
        Clock.instant=datetime(2026,12,30,11,45,tzinfo=UTC)
        self.enterContext(patch("backfill.datetime",Clock))
        self.enterContext(patch("backfill.time", SimpleNamespace(time=lambda:Clock.instant.timestamp(),monotonic=lambda:100)))

    async def go(self,src="source"):
        return await bf.step(self.client,"device",self.hist,src,self.state)

    def advance(self,seconds=31):
        Clock.instant+=timedelta(seconds=seconds)

    async def test_resumes_and_preserves_poll_table(self):
        self.client._request.return_value=[{"datasets":[{"id":"flow_temperature","data":[{"x":"2026-12-30T08:13:11","y":37}]}]}]
        row=await self.go()
        self.assertEqual((row["kind"],row["points"]),(WATER,1))
        self.assertEqual(self.hist.db.execute("SELECT COUNT(*) FROM polls").fetchone()[0],0)
        self.assertEqual(self.hist.db.execute("SELECT COUNT(*) FROM reports").fetchone()[0],1)
        self.hist.db.close()
        self.hist=History(self.path)
        self.state={"_backfill_days":2}
        self.assertEqual((await self.go())["status"],"paused")
        self.client._request.return_value=[]
        order=[]
        for _ in range(7):
            self.advance()
            row=await self.go()
            order.append((row["day"],row["kind"]))
        self.assertEqual(order, [("2026-12-30",k) for k in (COMFORT,ENERGY,bf.MODES)]
                         +[("2026-12-29",k) for k in bf.KINDS])
        self.assertTrue(all(c.kwargs["method"]=="GET" for c in self.client._request.await_args_list))
        self.advance()
        self.assertEqual((await self.go())["status"],"complete")
        self.assertEqual((await self.go("other"))["kind"],WATER)
        self.advance(3600)
        self.assertEqual((await self.go())["kind"],WATER)

    async def test_transient_and_unsupported_errors(self):
        error=Exception("private URL")
        error.status=400
        self.client._request.side_effect=error
        self.assertEqual((await self.go())["status"],"failed")
        self.assertNotIn("private",json.dumps(self.state["reports"]))
        self.client._request.side_effect=None
        for kind in (COMFORT,ENERGY,bf.MODES,COMFORT):
            self.advance()
            self.assertEqual((await self.go())["kind"],kind)

    async def test_rate_limit_survives_restart(self):
        error=Exception("private URL")
        error.status=429
        self.client._request.side_effect=error
        self.assertGreaterEqual((await self.go())["wait"],1800)
        self.advance(100)
        self.state={}
        self.assertEqual((await self.go())["status"],"paused")
        self.assertEqual(self.client._request.await_count,1)

    async def test_cancelled_window(self):
        self.client._request.side_effect=asyncio.CancelledError
        with self.assertRaises(asyncio.CancelledError):
            await self.go()
        self.assertEqual((await self.go())["status"],"paused")
        self.advance(91)
        self.client._request.side_effect=None
        self.assertEqual((await self.go())["kind"],WATER)

    async def test_cli_matches_account_and_calls_errorlog_once(self):
        key="private"
        src=source_key("Home","user@example.org",key)
        self.hist.db.execute("INSERT INTO polls VALUES(?,1,NULL,'{}')",(src,))
        self.hist.db.commit()
        self.client.get_context=AsyncMock(return_value=SimpleNamespace(buildings=[
            SimpleNamespace(air_to_water_units=[SimpleNamespace(id=key,capabilities=None)])]))
        log=SimpleNamespace(refresh=AsyncMock())
        with patch.dict("sys.modules",{"errorlog":log}),patch("backfill.asyncio.sleep",new_callable=AsyncMock),patch("builtins.print"):
            self.assertEqual(await bf.run(self.client,"other@example.org",self.hist,2,1),2)
            log.refresh.assert_not_awaited()
            self.assertEqual(await bf.run(self.client,"user@example.org",self.hist,2,1),0)
            log.refresh.assert_awaited_once()
            self.assertEqual(self.client._request.await_count,1)

    async def test_old_empty_and_recent_windows_rechecked_without_starvation(self):
        # A family with a stale checkpoint cannot monopolize all new work.
        db=self.hist.db
        bf._prepare(db)
        ts=int(Clock.instant.timestamp())
        with db:
            db.executemany("INSERT INTO backfill_days VALUES(?,?,?,?,?,?,?)",[
                ("source","2026-12-29",bf.WATER,"done",4,0,ts-10),
                ("source","2026-12-29",bf.ENERGY,"empty",0,0,ts-30),
                ("source","2026-12-25",bf.COMFORT,"empty",0,0,ts-60)])
        self.state["_backfill_days"]=10
        jobs=[]
        for _ in range(12):
            result=await self.go()
            jobs.append((result["day"],result["kind"]))
            self.advance()
        self.assertEqual(jobs[0],("2026-12-30",bf.WATER))
        self.assertEqual(jobs[3],("2026-12-25",bf.COMFORT))
        self.assertEqual(jobs[7],("2026-12-29",bf.ENERGY))
        self.assertEqual(jobs[11],("2026-12-29",bf.WATER))
        old=db.execute("SELECT due FROM backfill_days WHERE day='2026-12-25' AND kind=?", (bf.COMFORT,)).fetchone()[0]
        self.assertGreaterEqual(old,ts+7*86400)
        recent=db.execute("SELECT due FROM backfill_days WHERE day='2026-12-29' AND kind=?", (bf.WATER,)).fetchone()[0]
        self.assertGreaterEqual(recent,ts+21600)

    async def test_failures_never_look_finished(self):
        exc=Exception("private")
        exc.status=400
        self.client._request.side_effect=exc
        for _ in range(4):
            self.assertEqual((await self.go())["status"],"failed")
            self.advance()
        self.assertEqual((await self.go())["status"],"paused")
        self.assertIn("Failed windows pending",self.state["reports"]["backfill"])

    async def test_fault_throttle_blocks_next_worker_and_live_telemetry(self):
        import telemetry
        src=source_key("Home","user@example.org","unit")
        self.hist.db.execute("INSERT INTO polls VALUES(?,1,NULL,'{}')",(src,))
        self.hist.db.commit()
        self.client.get_context=AsyncMock(return_value=SimpleNamespace(buildings=[
            SimpleNamespace(air_to_water_units=[SimpleNamespace(id="unit",capabilities=None)])]))
        async def limited(client,key,history,source,state):
            state["_report_due"]["all"]=telemetry.time.monotonic()+1800
            state["reports"]["faults"]="HTTP 429"
            return True
        log=SimpleNamespace(refresh=AsyncMock(side_effect=limited))
        with patch.dict("sys.modules",{"errorlog":log}),patch("builtins.print") as out:
            self.assertEqual(await bf.run(self.client,"user@example.org",self.hist,2,1),1)
            self.assertIn("HTTP 429",str(out.call_args_list))
            self.assertEqual(await bf.run(self.client,"user@example.org",self.hist,2,1),1)
        log.refresh.assert_awaited_once()
        self.assertEqual((await self.go(src))["status"],"paused")
        await telemetry.refresh(self.client,"unit",self.hist,src,{},True)
        self.client._request.assert_not_awaited()
