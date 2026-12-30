import asyncio,tempfile
from types import SimpleNamespace
from aiohttp.test_utils import TestClient,TestServer
from aiomelcloudhome.models.atw import ATWUnit
from pymelcloud.atw_device import AtwDevice
import monitor as m

async def run():
    u=ATWUnit.model_validate(dict(id="1",name="A",settings=[dict(name="OperationMode",value="FreezeStat"),dict(name="TankWaterTemperature",value="46.1")]))
    assert m.home(u)[:2]==("Freeze protection",46.1)
    v=AtwDevice({"Device":{"FlowTemperature":38}},SimpleNamespace(account=None))
    v._state={"OperationMode":1,"TankWaterTemperature":42}
    assert m.classic(v)[:4]==("Hot water",42,None,38)
    v._state={"OperationMode":2,"DefrostMode":2}
    assert m.classic(v)[0]=="Space heating" and m.classic(v)[-1]==2
    with tempfile.TemporaryDirectory() as path:
        m.DATA=m.Path(path)
        state={}
        t=asyncio.create_task(m.monitor(state,"Demo",None))
        await asyncio.sleep(.1)
        async with TestClient(TestServer(m.dashboard({"Demo":state}))) as client:
            assert "Barcelona" in await (await client.get("/")).text()
            assert len((await (await client.get("/data")).json())["rows"])>=1440
            assert "Hot water" in await (await client.get("/history.csv")).text()
            assert (await client.post("/data")).status==405
        t.cancel()
        state["db"].close()
    print("OK")
asyncio.run(run())
