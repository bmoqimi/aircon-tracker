"""Upgrade helper for a running legacy tracker. Never reads a login or opens a port."""
import json
import time
from contextlib import closing
from urllib.request import build_opener, ProxyHandler

import asyncio
import event_worker
from history import History
from weather import match_source, refresh, _LocalOnly, next_refresh


async def watch():
    opener = build_opener(ProxyHandler({}), _LocalOnly())
    retry = 0
    due = 0
    while retry < 5:
        try:
            url = f"http://127.0.0.1:18793/data?service=Home&analysis=1&from={int(time.time())-600}"
            with opener.open(url, timeout=8) as response:
                data = json.load(response)
            if "analysis" in data:
                print("Updated tracker is managing its own archive.")
                return
            h = History()
            with closing(h.db):
                source = match_source(h, data)
                if time.time() >= due:
                    print("Weather", (await refresh(h,source))["status"],flush=True)
                    due = time.time()+next_refresh()
            print(event_worker.refresh(),flush=True)
            retry = 0
        except Exception as exc:
            print("Archive refresh delayed", type(exc).__name__,flush=True)
            retry += 1
        await asyncio.sleep(60)


if __name__ == "__main__":
    asyncio.run(watch())
