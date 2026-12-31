import time
import unittest
from unittest.mock import Mock,patch
from aiohttp.test_utils import TestClient,TestServer
from history import History
import events
import xiaomi_gateway as x


class Gateway(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.h=History(":memory:")
        self.addCleanup(self.h.db.close)

    def test_windows_locale(self):
        try:
            import mijiaAPI
        except ImportError:
            self.skipTest("Optional Xiaomi package missing")
        with patch("locale.getlocale",return_value=("English_United Kingdom","utf8")):
            client=x.new_client("de")
            self.assertEqual(client.locale,"en_GB")
            self.assertTrue(client.service_login_url.endswith("_locale=en_GB"))
            self.assertIn("&sid=xiaomiio&",client.service_login_url)
            self.assertIn("&sid=mijia&",x.new_client("cn").service_login_url)

    async def test_auto_pair_unique_names_only(self):
        client=Mock()
        state=dict(client=client,auto_pair=True)
        devices=[dict(name=p,model="miaomiaoce.sensor_ht.t2",did="blt."+str(i))
                 for i,p in enumerate(("sensor bedroom","Floor"," ceiling ","floor"))]
        with patch.object(x,"start_monitor") as start:
            client.get_devices_list.return_value=devices
            await x.discover(state)
            start.assert_not_called()
            client.get_devices_list.return_value=devices[:3]
            await x.discover(state)
            start.assert_called_once_with(state,{"ceiling":"blt.2","floor":"blt.1"},None)

    async def test_auto_pair_from_login_form(self):
        client=TestClient(TestServer(x.create()))
        await client.start_server()
        try:
            gateway=Mock()
            gateway.get_devices_list.return_value=[dict(name=p,model="miaomiaoce.sensor_ht.t2",did="blt."+p)
                                                    for p in ("ceiling","floor")]
            with patch.object(x,"qr_start",return_value=(gateway,{},b"dummy")),patch.object(x,"start_monitor") as start:
                headers={"Host":x.HOST,"Origin":"http://"+x.HOST}
                result=await client.post("/login",headers=headers,data={"region":"de","auto_pair":"yes"})
                self.assertEqual(result.status,200)
                for _ in range(50):
                    if not (await (await client.get("/status",headers=headers)).json())["busy"]:
                        break
                start.assert_called_once()
        finally:
            await client.close()

    def test_mibeacon_values(self):
        c=Mock()
        t=int(time.time())
        c._request.return_value=[dict(time=t,value='["f200"]'),dict(time=t-1,value="f6ff"),
                                 dict(time=t-2,value="ffff",did="other")]
        rows,cursor=x.page(c,"a","ceiling","temperature",t,t)
        self.assertEqual([r["temperature"] for r in rows],[24.2,-1])
        self.assertEqual(cursor,t-2)
        c._request.return_value=[dict(time=t*1000,value="1202")]
        self.assertEqual(x.page(c,"a","floor","humidity",t,t)[0][0]["humidity"],53)
        c._request.return_value=[dict(time=t-401*86400,value="1202")]
        self.assertEqual(x.page(c,"a","floor","humidity",t,t),([],None))

    async def test_device_failure_separate_from_login(self):
        state={}
        client=Mock()
        client.get_devices_list.side_effect=ValueError("private")
        with patch.object(x,"qr_start",return_value=(client,{},b"dummy")):
            await x.authenticate(state,"de")
        self.assertIn("device discovery failed",state["message"])
        self.assertNotIn("private",state["message"])
        self.assertIsNone(state["png"])
        self.assertIs(state["client"],client)
        client.get_devices_list.side_effect=None
        client.get_devices_list.return_value=[dict(name=p,model="miaomiaoce.sensor_ht.t2",did="blt."+p)
                                              for p in ("ceiling","floor")]
        await x.discover(state)
        self.assertEqual(len(state["found"]),2)
        client._complete_qr_login.assert_called_once()

    async def test_unconfirmed_login(self):
        state={}
        with patch.object(x,"qr_start",return_value=(Mock(),{},b"dummy")),patch.object(
                x,"qr_finish",side_effect=KeyError("private")):
            await x.authenticate(state,"de")
        self.assertNotIn("client",state)
        self.assertNotIn("private",state["message"])
        self.assertIsNone(state["png"])

    def test_device_selection(self):
        one=dict(did="blt.example",model="miaomiaoce.sensor_ht.t2",name="ceiling")
        self.assertEqual(len(x.sensors([one,one,dict(one,did="abc"),dict(one,model="fan.test")])),1)

    def test_history(self):
        c=Mock()
        t=int(time.time())
        c._request.return_value=[dict(time=t,value="[22.1]"),dict(time=t-10,value="19"),
                                  dict(time=t+1,value="32"),dict(time=t,key="4102",value="41")]
        rows,cursor=x.page(c,"a","floor","temperature",t,t)
        self.assertEqual(cursor,t-11)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["temperature"],22.1)
        self.assertEqual(c._request.call_args.args[1]["key"],"4100")
        c._request.return_value=[dict(time=t,value="unknown")]
        with self.assertRaises(ValueError):
            x.page(c,"a","floor","humidity",t,t)

    def test_physical_positions_keep_raw_ids(self):
        import history
        devices={"ceiling":"a","floor":"b"}
        x.bind(self.h,"src",devices,None)
        self.h.db.execute("CREATE TABLE bedroom_reversed AS SELECT * FROM bedroom_binding")
        for source in ("src","other"):
            self.h.series(source,"xiaomi_floor_temperature",[dict(time="2026-12-30T00:00:00Z",value=31)])
            self.h.series(source,"xiaomi_ceiling_humidity",[dict(time="2026-12-30T00:01:00Z",value=54)])
        def keys(src):
            return [r["metric"] for r in self.h.read(src,0,2000000000)[1]]
        self.assertEqual(keys("src"),["xiaomi_ceiling_temperature","xiaomi_floor_humidity"])
        self.assertEqual(keys("other"),["xiaomi_floor_temperature","xiaomi_ceiling_humidity"])
        self.assertTrue(history.reversed_pair(self.h.db,"src"))
        self.h.db.execute("UPDATE bedroom_reversed SET digest='other'")
        self.assertEqual(keys("src"),keys("other"))

    def test_updated_names(self):
        items=[("a","heater","ht"),("b","further","ht"),("c","sensor bedroom","ht")]
        self.assertEqual(x.named_pair(items),{"ceiling":"a","floor":"b"})
        self.assertIsNone(x.named_pair(items+[("d","heater","ht")]))

    def test_mapping_locked(self):
        devices={"ceiling":"a","floor":"b"}
        x.bind(self.h,"src",devices,False)
        x.bind(self.h,"src",devices,True)
        with self.assertRaises(ValueError):
            x.bind(self.h,"src",{"ceiling":"b","floor":"a"},True)

    def test_no_retroactive_deltas(self):
        points=[dict(metric="xiaomi_placement_verified",t=1000,value=1),
                dict(metric="xiaomi_floor_temperature",t=1005,value=20),
                dict(metric="xiaomi_ceiling_temperature",t=1010,value=26),
                dict(metric="xiaomi_placement_verified",t=1100,value=0)]
        result=events.analyze([],points,[999,1015,1180])["incidents"]
        self.assertNotIn("bedroom",result[0])
        self.assertEqual(result[1]["bedroom"]["delta"],6)
        self.assertNotIn("bedroom",result[2])

    async def test_local_only(self):
        client=TestClient(TestServer(x.create()))
        await client.start_server()
        try:
            self.assertEqual((await client.get("/status")).status,403)
            headers={"Host":x.HOST}
            self.assertEqual((await client.post("/login",headers=headers)).status,403)
            status=await (await client.get("/status",headers=headers)).json()
            self.assertFalse(status["qr"])
            self.assertFalse(status["paired"])
            headers["Origin"]="http://"+x.HOST
            self.assertEqual((await client.post("/login",headers=headers,data={"region":"invalid"})).status,400)
            self.assertEqual((await client.post("/pair",headers=headers,data={"ceiling":0,"floor":0})).status,400)
        finally:
            await client.close()
