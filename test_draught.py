import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from aiohttp.test_utils import TestClient, TestServer

import draught as d
import smartlife as s


class Signals(unittest.TestCase):
    def setUp(self):
        self.rows = [dict(t=t,power=True,error=False,mode="Idle",operation="Stop",
                          zone_mode="HeatFlowTemperature") for t in range(1200,2040,60)]
        self.points = [dict(t=t,value=v,metric="xiaomi_"+k+"_temperature")
                       for t,v,k in [(1300,26,"ceiling"),(1310,23,"floor"),
                                     (1900,25,"ceiling"),(1950,22,"floor")]]

    def test_rules(self):
        self.assertTrue(d.candidate(self.rows,self.points,2000,0))
        self.assertFalse(d.candidate(self.rows,self.points,2000,1300))
        self.assertFalse(d.candidate(self.rows,self.points,3000,0))
        self.assertFalse(d.candidate(self.rows[:6]+self.rows[7:],self.points,2000,0))
        self.assertFalse(d.candidate(self.rows,self.points[:-1],2000,0))
        for change in [dict(mode="Space heating"),dict(error=True),dict(power=False)]:
            rows = self.rows.copy()
            rows[6] = dict(rows[6],**change)
            self.assertFalse(d.candidate(rows,self.points,2000,0))
        for change in [dict(value=26.5),dict(t=1300),dict(value=12)]:
            points = self.points.copy()
            points[2] = dict(points[2],**change)
            self.assertFalse(d.candidate(self.rows,points,2000,0))

    def test_placement_required(self):
        h = d.History(":memory:")
        self.addCleanup(h.db.close)
        with patch.object(h,"read",return_value=(self.rows,self.points,[])):
            self.assertFalse(d.evidence(h,"home",2000,0))
            h.db.execute("INSERT INTO reports VALUES('home','xiaomi_placement_verified','a',100,1,100)")
            self.assertTrue(d.evidence(h,"home",2000,0))


class Shutdown(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/"test.sqlite"
        def history(factory=s.History):
            return factory(self.path)
        for obj,name,value in [(d,"History",history),(d,"active_check",lambda:"home"),
                               (s,"active_check",lambda:"home"),(s,"History",history),
                               (d.time,"sleep",lambda t:None)]:
            patcher = patch.object(obj,name,value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.control = d.Guard("unit","home")
        self.api = Mock()
        self.temp = dict(unit="C",min=0,max=500,scale=1)
        self.spec = dict(functions=[dict(code="switch",type="Boolean")],status=[
            dict(code="switch",type="Boolean"),
            dict(code="mode",type="Enum",values={"range":["hot","cold"]}),
            dict(code="fan_speed_enum",type="Enum",values={"range":["low","auto"]}),
            *[dict(code=k,type="Integer",values=self.temp) for k in ("temp_set","temp_current")]])
        self.status = dict(switch=True,mode="hot",fan_speed_enum="low",temp_set=250,temp_current=222)
        self.item = dict(id="unit",online=True,category="wk",product_id="pid")
        def read(path,params):
            self.item["status"] = [dict(code=k,value=v) for k,v in self.status.items()]
            return dict(success=True,result=self.spec if path.endswith("specifications") else [self.item])
        def off(path,params,body):
            self.status["switch"] = False
            return dict(success=True,result=True)
        self.api.get.side_effect = read
        self.api.post.side_effect = off

    def arm(self):
        self.control.action(self.api,"test-off")
        self.assertTrue(self.control.tested)
        self.status["switch"] = True
        self.control.action(self.api,"arm")
        self.assertTrue(self.control.armed)
        self.api.post.reset_mock()
        return s.sample(self.api,"unit",{})

    def test_one_shot(self):
        v = self.arm()
        with patch.object(d,"evidence",return_value=False):
            self.control.tick(self.api,v)
            self.api.post.assert_not_called()
        with patch.object(d,"evidence",return_value=True):
            for _ in range(3):
                self.control.tick(self.api,v)
        self.api.post.assert_called_once_with("/v1.1/m/thing/unit/commands",None,
                                              {"commands":[{"code":"switch","value":False}]})
        self.assertFalse(self.control.armed)
        with d.closing_history() as h:
            self.assertEqual(h.db.execute("SELECT COUNT(*) FROM beca_actions WHERE outcome='reported off'").fetchone()[0],2)

    def test_changed_identity(self):
        v = self.arm()
        self.item["product_id"] = "other"
        with patch.object(d,"evidence",return_value=True):
            self.control.tick(self.api,v)
        self.api.post.assert_not_called()
        self.assertFalse(self.control.armed)

    def test_timeout_consumes_permission(self):
        v = self.arm()
        self.api.post.side_effect = TimeoutError()
        with patch.object(d,"evidence",return_value=True):
            with self.assertRaises(TimeoutError):
                self.control.tick(self.api,v)
            self.control.tick(self.api,v)
        self.assertEqual(self.api.post.call_count,1)
        self.assertFalse(self.control.tested)

    def test_expiry_or_manual_change(self):
        for case in ("expiry","manual","offline"):
            v = self.arm()
            if case == "expiry":
                self.control.deadline = 0
            elif case == "manual":
                v["beca_target"] = 26
            else:
                v = {"beca_online":0}
            with patch.object(d,"evidence",return_value=True):
                self.control.tick(self.api,v)
            self.api.post.assert_not_called()
            self.assertFalse(self.control.armed)

    def test_recovery_before_send(self):
        v = self.arm()
        with patch.object(d,"evidence",side_effect=[True,False]):
            self.control.tick(self.api,v)
        self.api.post.assert_not_called()

    def test_bad_readback(self):
        self.api.post.side_effect = None
        self.api.post.return_value = dict(success=True,result=True)
        self.control.action(self.api,"test-off")
        self.assertFalse(self.control.tested)
        self.control.action(self.api,"arm")
        self.assertFalse(self.control.armed)

    def test_inhibits(self):
        for obj,change in [(self.item,dict(online=False)),(self.item,dict(model="BAC-3000ELW")),
                           (self.spec,dict(functions=[])),(self.status,dict(mode="cold")),
                           (self.status,dict(fan_speed_enum="auto")),(self.status,dict(temp_current=180))]:
            with patch.dict(obj,change), self.assertRaises(ValueError):
                self.control.action(self.api,"test-off")
        self.api.post.assert_not_called()

    async def test_local_routes(self):
        headers={"Host":s.HOST,"Origin":"http://"+s.HOST}
        with patch.object(s,"request_qr",return_value=(("login","token","code"),b"qr")), \
             patch.object(s,"finish",return_value=self.api), \
             patch.object(s,"discover",return_value=[("unit",("Bedroom","wk",True))]):
            async with TestClient(TestServer(s.create())) as client:
                async def post(op,**data):
                    return await client.post("/"+op,headers=headers,data=data)
                await post("qr",code="FAKE1234")
                await post("check")
                await post("select",index="0")
                async def token():
                    return (await (await client.get("/status",headers=headers)).json())["protection"]["nonce"]
                data = dict(nonce=await token(),confirm="BAC-3000ALW")
                self.assertEqual((await post("arm",**data)).status,409)
                self.assertEqual((await post("test-off")).status,409)
                self.assertEqual((await client.post("/test-off",headers={"Host":s.HOST},data=data)).status,403)
                self.api.post.assert_not_called()
                self.assertTrue((await (await post("test-off",**data)).json())["protection"]["tested"])
                self.assertEqual((await post("test-off",**data)).status,409)
                self.status["switch"] = True
                data["nonce"] = await token()
                self.assertTrue((await (await post("arm",**data)).json())["protection"]["until"])
                self.assertFalse((await (await post("disarm")).json())["protection"]["until"])
                self.assertEqual(self.api.post.call_count,1)
