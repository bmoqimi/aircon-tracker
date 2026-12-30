"""Offline fakes only. No Bluetooth stack or installed Bleak dependency required."""
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import xiaomi_ble as ble
from history import History

ADDRESS="02:00:00:00:00:01"
SECOND="02:00:00:00:00:02"
SPEC={"address":ADDRESS,"model":"LYWSD03MMC"}


def profile(service,*chars):
    return SimpleNamespace(uuid=service,characteristics=[
        SimpleNamespace(uuid=char,properties=["read"]) for char in chars])


class Client:
    def __init__(self,address=ADDRESS):
        self.address=address
        self.services=[profile(ble.INFO,ble.MODEL),profile(ble.ENVIRONMENT,ble.TEMPERATURE,ble.HUMIDITY)]
        self.payload={ble.MODEL:b"LYWSD03MMC",ble.TEMPERATURE:(2130).to_bytes(2,"little"),
                      ble.HUMIDITY:(4525).to_bytes(2,"little")}
        self.calls=[]
        self.closed=False

    async def __aenter__(self):
        return self

    async def __aexit__(self,*args):
        self.closed=True

    async def read_gatt_char(self,char,*,use_cached):
        self.calls.append((char.uuid,use_cached))
        return self.payload[char.uuid]


class Sensors(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.hist=History(":memory:")
        self.addCleanup(self.hist.db.close)
        self.sensor=ble.configure({"ceiling":SPEC})[0]
        self.client=Client()
        self.factory=Mock(return_value=self.client)
        rows=[{"t":int(time.time())-i,"mode":"Idle"} for i in [120,60,0]]
        self.hist.add("home-test",rows)
        self.data={"rows":rows,"active":True,"source":"Home"}
        self.enterContext(patch("xiaomi_ble.home_data",return_value=self.data))
        self.printed=self.enterContext(patch("builtins.print"))

    def test_strict_selection(self):
        self.assertNotIn(ADDRESS,repr(self.sensor))
        for config in ({},{"room":SPEC},{"ceiling":SPEC,"floor":SPEC},
                       {"floor":dict(SPEC,address="invalid")},{"floor":dict(SPEC,model="unknown")},
                       {"floor":dict(SPEC,other="unused")}):
            with self.assertRaises(ValueError):
                ble.configure(config)

    def test_bad_values_and_sentinels(self):
        for value,temp in [(0x8000,True),(0xffff,False),(6001,True),(9901,False)]:
            with self.assertRaises(ValueError):
                ble.decode(value.to_bytes(2,"little"),temperature=temp)
        for malformed in (b"",b"\x00",b"1234",True):
            with self.assertRaises(ble.Unsupported):
                ble.decode(malformed,temperature=True)

    async def test_standard_reads_only(self):
        c,h,t=await ble.read(self.sensor,self.factory)
        self.assertEqual((c,h),(21.3,45.25))
        self.assertTrue(t.endswith("+00:00"))
        self.assertTrue(self.client.closed)
        self.assertEqual(self.client.calls,[(ble.MODEL,False),(ble.TEMPERATURE,False),(ble.HUMIDITY,False)])
        self.assertIs(self.factory.call_args.kwargs["pair"],False)

    async def test_unsupported(self):
        for fault in ("address","model","no_service","no_read","ambiguous"):
            client=Client()
            if fault=="address": client.address=SECOND
            if fault=="model": client.payload[ble.MODEL]=b"other"
            if fault=="no_service": client.services.pop()
            if fault=="no_read": client.services[-1].characteristics[0].properties=["notify"]
            if fault=="ambiguous": client.services.append(client.services[-1])
            with self.assertRaises(ble.Unsupported):
                await ble.read(self.sensor,Mock(return_value=client))
            self.assertTrue(client.closed)
            self.assertLessEqual(len(client.calls),1)

    async def test_storage_and_privacy(self):
        sensors=ble.configure({"ceiling":SPEC,"floor":dict(SPEC,address=SECOND)})
        result=await ble.collect(self.hist,sensors,Mock(side_effect=[self.client,Client(SECOND)]))
        self.assertEqual(result,0)
        rows,points,_=self.hist.read("home-test",0,int(time.time()))
        self.assertEqual(len(rows),3)
        self.assertEqual({p["metric"] for p in points},
            {f"xiaomi_{pos}_{metric}" for pos in ble.POSITIONS for metric in ("temperature","humidity")})
        self.assertNotIn(ADDRESS,str(self.printed.call_args_list)+str(points))

    async def test_fail_closed(self):
        self.data["active"]=False
        self.assertEqual(await ble.collect(self.hist,[self.sensor],self.factory),2)
        self.factory.assert_not_called()
        self.assertEqual(self.hist.read("home-test",0,int(time.time()))[1],[])

    async def test_invalid_pair_discarded(self):
        self.client.payload[ble.HUMIDITY]=b"\xff\xff"
        self.assertEqual(await ble.collect(self.hist,[self.sensor],self.factory),1)
        self.assertEqual(self.hist.read("home-test",0,int(time.time()))[1],[])

    async def test_private_error_suppressed(self):
        self.factory.side_effect=OSError(ADDRESS)
        self.assertEqual(await ble.collect(self.hist,[self.sensor],self.factory),1)
        self.assertNotIn(ADDRESS,str(self.printed.call_args_list))
