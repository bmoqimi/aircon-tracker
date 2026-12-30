import unittest
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
from aiohttp.test_utils import TestClient,TestServer
import background as b
import lan_view


class Checks(unittest.IsolatedAsyncioTestCase):
    def test_check_persists_backup_status(self):
        from tracker import monitor_info
        storage={"status":"ok","databases":{"tracker":{"backup_date":"2026-12-30"}}}
        with tempfile.TemporaryDirectory() as folder,patch.object(b,"DATA",Path(folder)), \
                patch.object(b,"ensure",return_value=("healthy",{})),patch.object(b,"lan_address",return_value="192.168.1.11"), \
                patch.object(b,"archive_health",side_effect=TimeoutError()),patch("db_maintenance.maintain",return_value=storage):
            self.assertIsNone(monitor_info(Path(folder)))
            b.check()
            report=json.loads((Path(folder)/"health.json").read_text())
            self.assertEqual(report["archive_error"],"TimeoutError")
            self.assertEqual(monitor_info(Path(folder))["backup"],"2026-12-30")
            self.assertEqual(report["lan"],"healthy")

    def test_recover(self):
        data={"active":True,"source":"Home","rows":[{"t":100}],"status":"Cloud read OK"}
        with patch.object(b,"probe",side_effect=[ConnectionRefusedError(),data,data]), \
             patch.object(b,"launch") as launch,patch.object(b.time,"sleep"),patch.object(b.time,"time",return_value=110):
            for _ in range(2):
                self.assertEqual(b.ensure(b.LOCAL,18793,"tracker.py")[0],"healthy")
            launch.assert_called_once_with("tracker.py")
        self.assertIn("delayed",b.health(18793,data,500))
        self.assertIn("sign-in",b.health(18794,{},500))
        self.assertIn("waiting",b.health(18797,{"linked":True},500))

    def test_do_not_kill_stalled_service(self):
        with patch.object(b,"probe",side_effect=TimeoutError()),patch.object(b,"launch") as launch:
            self.assertIn("unresponsive",b.ensure(b.LOCAL,18794,"xiaomi_gateway.py")[0])
            launch.assert_not_called()

    def test_lan_selection(self):
        with patch.dict(b.os.environ,{"ECODAN_LAN":""}),patch.object(b.socket,"gethostbyname_ex") as addresses:
            addresses.return_value=("",[],["169.254.1.1","192.168.1.11"])
            self.assertEqual(b.lan_address(),"192.168.1.11")
            addresses.return_value[2].append("10.0.0.1")
            self.assertIsNone(b.lan_address())
        self.assertEqual(lan_view.public_data({"local":True,"vault":"private","rows":[],"thermostat":{}}),
                         {"local":False,"rows":[]})

    async def test_only_read_routes(self):
        with self.assertRaises(ValueError):
            lan_view.create("0.0.0.0")
        async with TestClient(TestServer(lan_view.create("192.168.1.11"))) as client:
            self.assertEqual((await client.get("/login/Home")).status,404)
            self.assertEqual((await client.post("/mark")).status,404)
            self.assertEqual((await client.post("/data")).status,405)
            self.assertEqual((await client.get("/data")).status,403)
