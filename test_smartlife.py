import unittest
from unittest.mock import Mock,patch
from aiohttp.test_utils import TestClient,TestServer
from history import History
import smartlife as s


class SmartLife(unittest.IsolatedAsyncioTestCase):
    def test_device_and_offline(self):
        api=Mock()
        device=dict(id="one",online=False,name="Beca",category="wk",status=[dict(code="switch",value=True)])
        api.get.side_effect=[dict(success=True,result=[dict(ownerId=1)]),
            dict(success=True,result=[device,dict(id="two",category="light")]),
            dict(success=True,result=[device]),dict(success=True,result=[device])]
        self.assertEqual(s.discover(api),[("one",("Beca","wk",False))])
        self.assertEqual(s.sample(api,"one",{}),{"beca_online":0})
        with self.assertRaises(ValueError):
            s.sample(api,"two",{})
        api.post.assert_not_called()

    def test_poll_and_replacement(self):
        api=Mock()
        api.get.side_effect=[dict(success=True,result=[dict(id="one",online=True,
            status=[dict(code="temp_current",value=225)])]),
            dict(success=True,result={"status":[dict(code="temp_current",type="Integer",
                values=dict(unit="C",scale=1,min=0,max=500))]})]
        values=s.sample(api,"one",{})
        self.assertEqual(values,dict(beca_online=1,beca_room=22.5))
        h=History(":memory:")
        self.addCleanup(h.db.close)
        for t,key in enumerate(["one","one","two"],101):
            s.record(h,"src",key,values,t)
        self.assertEqual(h.db.execute("SELECT COUNT(*) FROM room_devices").fetchone()[0],2)
        self.assertEqual(h.db.execute("SELECT COUNT(*) FROM reports").fetchone()[0],6)

    async def test_signin_without_hardware(self):
        client=TestClient(TestServer(s.create()))
        await client.start_server()
        try:
            headers={"Host":s.HOST,"Origin":"http://"+s.HOST}
            self.assertEqual((await client.get("/status")).status,403)
            self.assertEqual((await client.post("/qr",headers={"Host":s.HOST})).status,403)
            with patch.object(s,"request_qr",return_value=(("login","secret","code"),b"qr")),patch.object(
                s,"finish",return_value=Mock()),patch.object(s,"discover",side_effect=[ValueError(),[]]):
                response=await client.post("/qr",headers=headers,data={"code":"FAKE1234"})
                self.assertTrue((await response.json())["qr"])
                self.assertNotIn("secret",await response.text())
                result=await (await client.post("/check",headers=headers)).json()
                self.assertTrue(result["linked"])
                self.assertFalse(result["qr"])
                result=await (await client.post("/refresh",headers=headers)).json()
                self.assertIn("replacement",result["message"])
                self.assertFalse((await (await client.post("/disconnect",headers=headers)).json())["linked"])
        finally:
            await client.close()
