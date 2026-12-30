import unittest
from unittest.mock import AsyncMock
from datetime import datetime, timezone
from history import History
import errorlog

class Faults(unittest.IsolatedAsyncioTestCase):
    def test_only_codes_and_times(self):
        row = dict(timestamp="2026-03-01T10:00:00+01:00",errorCode="e4",
                   clearedTimestamp="2026-03-01T10:05:00+01:00",errorReason="private")
        now = int(datetime(2026,3,1,11,tzinfo=timezone.utc).timestamp())
        data = errorlog.parse([row,row,dict(row,errorCode="P1"),dict(row,errorCode="private note")],now)
        self.assertEqual(data["error_event"][0]["value"],3)
        self.assertEqual(data["error_code_E4"][0]["time"],"2026-03-01T09:00:00+00:00")
        self.assertIn("error_cleared_P1",data)
        self.assertNotIn("private",str(data).lower())
        self.assertEqual(errorlog.parse([],now),{})
        for payload in ({},None,[{"timestamp":"2026-03-01T10:00:00"}]):
            with self.assertRaises(ValueError):
                errorlog.parse(payload,now)

    async def test_throttle_and_isolation(self):
        h = History(":memory:")
        self.addCleanup(h.db.close)
        client = AsyncMock()
        client._request.return_value = [dict(timestamp=datetime.now(timezone.utc).isoformat(),errorCode="F4")]
        state = {}
        await errorlog.refresh(client,"unit",h,"A",state)
        await errorlog.refresh(client,"unit",h,"A",state)
        client._request.assert_awaited_once_with("/monitor/atwunit/unit/errorlog",method="GET")
        self.assertEqual(len(h.read("A",0,2**40)[1]),2)
        self.assertFalse(h.read("B",0,2**40)[1])
        fault = RuntimeError("private")
        fault.status = 429
        client._request.side_effect = fault
        state = {}
        await errorlog.refresh(client,"unit",h,"A",state)
        self.assertIn("all",state["_report_due"])
        self.assertNotIn("private",str(state))
