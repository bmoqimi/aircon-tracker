"""Synthetic-only tests. No production session data or API requests."""
import asyncio
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from aiohttp.test_utils import TestClient,TestServer
from reader_session import SessionFile, remember
import smartlife as s
import xiaomi_gateway as x
from history import History


class ReaderSession(unittest.IsolatedAsyncioTestCase):
    @unittest.skipUnless(sys.platform=="win32","Windows DPAPI")
    def test_roundtrip(self):
        self.assertEqual(SessionFile("xiaomi").path.name,"xiaomi.dpapi")
        with tempfile.TemporaryDirectory() as d:
            store=SessionFile("xiaomi",d)
            obj=dict(dummy="synthetic-value")
            store.save(obj)
            self.assertNotIn(b"synthetic-value",store.path.read_bytes())
            self.assertEqual(store.load(),obj)
            store.path.write_bytes(b"bad")
            with self.assertRaises(Exception):
                store.load()
            store.clear()
            self.assertIsNone(store.load())

    def test_opt_in_and_windows_failure(self):
        store=Mock()
        state=dict(store=store)
        remember(state,{})
        store.save.assert_not_called()
        state.update(remember=True)
        store.save.side_effect=OSError("private")
        remember(state,{})
        self.assertNotIn("private",state["storage"])
        self.assertIn("could not",state["storage"])

    async def test_xiaomi_restart(self):
        store=Mock()
        pair=dict(ceiling="blt.1",floor="blt.2")
        store.load.return_value=dict(region="de",auth={},devices=pair,source="abc")
        state={"store":store}
        with patch.object(x,"new_client"),patch.object(x,"History",return_value=History(":memory:")),patch.object(
                x,"active_check",side_effect=[ValueError(),"abc"]),patch.object(x.asyncio,"sleep"),patch.object(
                x,"monitor") as monitor,patch.object(x,"placement") as place:
            x.restore(state)
            await state["task"]
            monitor.assert_awaited_once_with(state,pair,"abc")
            place.assert_not_called()
        state["client"].auth_data={"passToken":"never","serviceToken":"dummy"}
        x.save_connection(state)
        self.assertEqual(store.save.call_args.args[0]["auth"],{"serviceToken":"dummy"})

    async def test_smartlife_restore_disconnect(self):
        try:
            import tuya_sharing
        except ImportError:
            self.skipTest("Optional Smart Life package")
        store=Mock()
        store.load.return_value=dict(token={"t":123,"expire_time":0},code="dummy",
                                    endpoint="https://example.invalid",key="abc",source="src")
        headers={"Host":s.HOST,"Origin":"http://"+s.HOST}
        started=asyncio.Event()
        async def hold(state,key,source):
            self.assertEqual((key,source),("abc","src"))
            state["api"].token_listener.update_token({})
            started.set()
            await asyncio.Event().wait()
        found=[("other",("other","wk",True)),("abc",("fan","wk",False))]
        with patch.object(s,"discover",side_effect=[OSError(),found]),patch.object(s,"poll",hold),patch.object(s.asyncio,"sleep") as pause:
            async with TestClient(TestServer(s.create(store))) as client:
                await asyncio.wait_for(started.wait(),3)
                pause.assert_any_await(120)
                status=await (await client.get("/status",headers=headers)).json()
                self.assertEqual(status["selected"],1)
                self.assertNotIn("dummy",str(status))
                self.assertEqual(store.save.call_args.args[0]["key"],"abc")
                status=await (await client.post("/disconnect",headers=headers)).json()
                store.clear.assert_called_once()
                self.assertFalse(status["linked"])

    async def test_xiaomi_disconnect(self):
        store=Mock()
        store.load.return_value=dict(region="de",auth={},devices=dict(ceiling="blt.1",floor="blt.2"),source="abc")
        headers={"Host":x.HOST,"Origin":"http://"+x.HOST}
        with patch.object(x,"new_client"),patch.object(x,"active_check",side_effect=ValueError()):
            async with TestClient(TestServer(x.create(store))) as client:
                status=await (await client.get("/status",headers=headers)).json()
                self.assertIn("Restored",status["storage"])
                self.assertTrue(status["signed_in"])
                await client.post("/disconnect",headers=headers)
                status=await (await client.get("/status",headers=headers)).json()
                store.clear.assert_called_once()
                self.assertFalse(status["signed_in"])
