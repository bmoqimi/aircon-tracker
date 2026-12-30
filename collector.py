"""Read-only adapters. No controls or raw API payload logging."""
import asyncio, time, hashlib
from datetime import datetime,timezone,timedelta
from aiohttp import ClientSession,ClientTimeout
from aiomelcloudhome import MELCloudHome
import pymelcloud
import monitor


EXTRA = {"room_target":"SetTemperatureZone1","zone2":"RoomTemperatureZone2","zone2_target":"SetTemperatureZone2",
         "flow_target":"SetHeatFlowTemperatureZone1","hz":"CompressorFrequency","forced":"ForcedHotWaterMode",
         "compressor":"CompressorStatus","pump":"WaterPumpStatus","valve":"ThreeWayValveStatus",
         "power":"Power","error":"IsInError","error_code":"ErrorCode","operation":"OperationMode",
         "produced":"ProducedEnergy","consumed":"ConsumedEnergy","humidity":"OutdoorHumidity",
         "firmware":"FirmwareVersion","controller":"ControllerModel","zone_mode":"OperationModeZone1"}
MEASURES = ("flow_temperature","return_temperature","room_temperature","energy")

def snapshot(unit,service):
    if service=="Home":
        get=unit.settings.get
        values=monitor.home(unit)
    else:
        def get(k):
            v=unit.get_state_prop(k)
            return v if v is not None else unit.get_device_prop(k)
        values=monitor.classic(unit)
    row=dict(zip(("mode",*monitor.FIELDS),values))
    row["t"]=int(time.time())
    stamp=get("LastCommunication")
    if stamp and len(str(stamp))<=48: row["device_time"]=str(stamp)
    for name,key in EXTRA.items():
        v=get(key)
        if name in ("room_target","zone2","zone2_target","flow_target","hz","humidity","produced","consumed"):
            v=monitor.number(v) if name not in ("produced","consumed","hz") else v
        if isinstance(v,(str,float,int,bool)) and len(str(v))<=64: row[name]=v
    if service=="Home" and unit.capabilities:
        for name,value in unit.capabilities.model_dump().items():
            if isinstance(value,bool): row[name]=value
    return row

async def telemetry(client,key,history,source,state,first):
    end=datetime.now(timezone.utc)
    start=end-timedelta(hours=24 if first else 2)
    for measure in MEASURES:
        try:
            async with asyncio.timeout(35):
                if measure=="energy":
                    points=await client.get_energy_telemetry(key,start,end)
                else:
                    points=await client.get_actual_telemetry(key,measure,start,end)
            n=history.series(source,measure,points)
            state["reports"][measure]=f"{n} points" if n else ("No values" if not points else "Unsupported format")
        except Exception as exc:
            state["reports"][measure]=type(exc).__name__
            if getattr(exc,"status",None) in (401,403,429): break
        await asyncio.sleep(2)

async def collect(service,account,history,state,success):
    delay=60
    renewal=False
    last_report=0
    while True:
        task=None
        try:
            async with ClientSession(timeout=ClientTimeout(total=40)) as session:
                if service=="Home":
                    client=MELCloudHome(username=account[0],password=account[1],session=session)
                else:
                    try:
                        token=await pymelcloud.login(*account,session=session)
                    except AttributeError:
                        state["status"]="Login response missing required data. Verify account and service."
                        return
                    if not token:
                        state["status"]="Sign-in failed"
                        return
                    devices=await pymelcloud.get_devices(token,session)
                while True:
                    async with asyncio.timeout(90):
                        if service=="Home":
                            ctx=await client.get_context()
                            units=[u for b in ctx.buildings for u in b.air_to_water_units]
                        else:
                            units=devices.get(pymelcloud.DEVICE_TYPE_ATW,[])
                        if len(units)!=1:
                            state["status"]=f"Found {len(units)} air-to-water units. Expected one."
                            return
                        unit=units[0]
                        if service=="Classic": await unit.update()
                        key=unit.id if service=="Home" else unit.device_id
                        src=hashlib.sha256(f"{service}/{account[0].lower()}/{key}".encode()).hexdigest()
                        if state.get("src",src)!=src:
                            state["status"]="Unit changed. Reconnect."
                            return
                        row=snapshot(unit,service)
                        history.add(src,[row])
                    if "src" not in state:
                        state["src"]=src
                        success()
                    state["status"]="Cloud read OK"
                    delay=60
                    renewal=False
                    if service=="Home" and (not last_report or time.monotonic()-last_report>=300) and (not task or task.done()):
                        task=asyncio.create_task(telemetry(client,key,history,src,state,not last_report))
                        last_report=time.monotonic()
                    await asyncio.sleep(60)
        except Exception as exc:
            auth="Authentication" in type(exc).__name__ or getattr(exc,"status",0) in (401,403)
            if auth and ("src" not in state or renewal):
                state["status"]="Sign-in failed. Reconnect locally."
                return
            renewal=auth
            state["status"]=f"{type(exc).__name__} · retry in {delay}s"
            await asyncio.sleep(delay)
            delay=min(delay*2,1800)
        finally:
            if task:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
