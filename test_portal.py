import unittest
from unittest.mock import patch
from aiohttp.test_utils import TestClient,TestServer
from aiohttp.web_request import BaseRequest
from history import History
import tracker


class Portal(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        app=tracker.create(History(":memory:"),lan="192.168.1.11",restore=False)
        self.client=TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def test_unified(self):
        local={"Host":tracker.HOST}
        for path in ("/","/login/Home","/login/Classic","/xiaomi/","/smartlife/"):
            r=await self.client.get(path,headers=local)
            self.assertEqual(r.status,200,path)
            self.assertIn("/portal.css",await r.text())
            self.assertIn("style-src 'self'",r.headers["Content-Security-Policy"])
        for name,key in (("xiaomi","signed_in"),("smartlife","linked")):
            prefix="/"+name
            r=await self.client.get(prefix,headers=local,allow_redirects=False)
            self.assertEqual(r.headers.get("Location"),prefix+"/")
            status=await self.client.get(prefix+"/status",headers=local)
            self.assertFalse((await status.json())[key])
            self.assertEqual((await self.client.get(prefix+"/qr.png",headers=local)).status,404)
            for origin,expected in (("https://example.com",403),("http://"+tracker.HOST,200)):
                r=await self.client.post(prefix+"/disconnect",headers=dict(local,Origin=origin))
                self.assertEqual(r.status,expected)

    async def test_lan(self):
        lan={"Host":"192.168.1.11:18793"}
        self.assertEqual((await self.client.get("/",headers=lan)).status,403)
        with patch.object(BaseRequest,"remote","192.168.1.22"):
            for path in ("/","/portal.css","/history.csv"):
                self.assertEqual((await self.client.get(path,headers=lan)).status,200)
            data=await (await self.client.get("/data?analysis=1",headers=lan)).json()
            self.assertFalse(data["local"])
            self.assertFalse({"vault","monitor","thermostat"} & data.keys())
            for path in ("/login/Home","/xiaomi/","/smartlife/status","/xiaomi/qr.png"):
                self.assertEqual((await self.client.get(path,headers=lan)).status,403)
            self.assertEqual((await self.client.post("/mark",headers=lan)).status,403)
            self.assertEqual((await self.client.get("/",headers={"Host":tracker.HOST})).status,403)
