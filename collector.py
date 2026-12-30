"""Read-only adapters. No controls or raw API payload logging."""
import asyncio, time, math, re
from datetime import datetime,timezone,timedelta
from aiohttp import ClientSession,ClientTimeout
from aiomelcloudhome import MELCloudHome
import pymelcloud
import monitor
import backfill, errorlog, weather
from telemetry import refresh, http_status, diagnostic, source_key, zone2_capability


EXTRA = {"room_target":"SetTemperatureZone1","zone2":"RoomTemperatureZone2","zone2_target":"SetTemperatureZone2",
         "flow_target":"SetHeatFlowTemperatureZone1","hz":"CompressorFrequency","forced":"ForcedHotWaterMode",
         "compressor":"CompressorStatus","pump":"WaterPumpStatus","valve":"ThreeWayValveStatus",
         "power":"Power","error":"IsInError","error_code":"ErrorCode","operation":"OperationMode",
         "produced":"ProducedEnergy","consumed":"ConsumedEnergy","humidity":"OutdoorHumidity",
         "standby":"InStandbyMode","zone2_mode":"OperationModeZone2","flow_target_2":"SetHeatFlowTemperatureZone2",
         "cool_flow_target":"SetCoolFlowTemperatureZone1","cool_flow_target_2":"SetCoolFlowTemperatureZone2",
         "firmware":"FirmwareVersion","controller":"ControllerModel","zone_mode":"OperationModeZone1"}
MEASURES = ("flow_temperature","return_temperature","room_temperature","energy_consumed")

def snapshot(unit,service):
    if service=="Home":
        get=unit.settings.get
        mode=monitor.HOME.get(unit.operation_mode,"Unknown")
    else:
        def get(k):
            v=unit.get_state_prop(k)
            return v if v is not None else unit.get_device_prop(k)
        mode=monitor.CLASSIC.get(unit.status,"Unknown")
    def numeric_field(k):
        v=unit.get_state_prop(k) if service=="Classic" and k=="DefrostMode" else get(k)
        return None if isinstance(v,bool) else v
    values=monitor.reading(mode,numeric_field)
    row=dict(zip(("mode",*monitor.FIELDS),values))
    row["t"]=int(time.time())
    stamp=get("LastCommunication")
    if stamp:
        try:
            when=datetime.fromisoformat(str(stamp).replace("Z","+00:00"))
            # pymelcloud documents Classic LastCommunication as UTC. Home has no such guarantee.
            if service=="Classic" and when.tzinfo is None:
                when=when.replace(tzinfo=timezone.utc)
            if len(str(stamp))>=16:
                row["device_time"]=when.isoformat()
        except (ValueError,TypeError,OverflowError):
            pass
    for name,key in EXTRA.items():
        v=get(key)
        if name in ("room_target","zone2","zone2_target","flow_target","flow_target_2","cool_flow_target","cool_flow_target_2"):
            v=monitor.number(numeric_field(key))
        elif name in ("consumed","produced","hz","humidity"):
            if isinstance(v,bool):
                continue
            try:
                v=float(v)
            except (TypeError,ValueError,OverflowError):
                continue
            if not math.isfinite(v) or v<0 or (name=="humidity" and v>100):
                continue
        if isinstance(v,(str,float,int,bool)) and len(str(v))<=64 and (not isinstance(v,float) or math.isfinite(v)):
            row[name]=v
    if service=="Home":
        zone2=zone2_capability(unit)
        if zone2 is not None:
            row["has_zone2"]=zone2
        caps=getattr(unit,"capabilities",None)
        if caps:
            for name,value in caps.model_dump().items():
                if isinstance(value,bool) or (isinstance(value,(int,float)) and math.isfinite(value)):
                    row[name]=value
        if getattr(unit,"rssi",None) is not None:
            row["context_rssi"]=unit.rssi
        frost=getattr(unit,"frost_protection",None)
        if frost:
            for field in ("active","enabled","zone1_active","zone2_active"):
                if field in frost.model_fields_set:
                    row["frost_"+field]=getattr(frost,field)
    else:
        if isinstance(get("HasError"),bool):
            row["error"]=get("HasError")
        # Model only. Never copy serials, user-assigned names or the units object.
        for i,info in enumerate((getattr(unit,"units",None) or [])[:4],1):
            model=info.get("model_number") or info.get("model")
            if model and re.fullmatch(r"[A-Za-z0-9._ /-]{1,40}",str(model)):
                row[f"model_{i}"]=str(model)
    return row

async def telemetry(client,key,history,source,state,first):
    # The pinned Home library provides GET transport. Report calls avoid the
    # per-measure endpoint that failed on the ATW deployment.
    if callable(getattr(type(client), "_request", None)):
        return await refresh(client,key,history,source,state,first)
    # Compatibility for public-method-only clients without report transport.
    end=datetime.now(timezone.utc)
    start=end-timedelta(hours=24 if first else 2)
    for measure in MEASURES:
        try:
            async with asyncio.timeout(35):
                if measure=="energy_consumed":
                    points=await client.get_energy_telemetry(key,start,end,measure="interval_energy_consumed")
                else:
                    points=await client.get_actual_telemetry(key,measure,start,end)
            n=history.series(source,measure,points)
            state["reports"][measure]=f"{n} points" if n else ("No values" if not points else "Unsupported format")
        except Exception as exc:
            state["reports"][measure]=diagnostic(exc)
            if http_status(exc) in (401,403,429): break
        await asyncio.sleep(2)

async def supplement(client,key,history,source,state,live=False,first=False):
    """Serialize report calls. Context polling continues independently."""
    reports = state.setdefault("reports",{})
    try:
        if live:
            await telemetry(client,key,history,source,state,first)
        if await errorlog.refresh(client,key,history,source,state):
            await asyncio.sleep(2)
        await backfill.step(client,key,history,source,state)
    except Exception as exc:
        reports["history"] = diagnostic(exc)


async def city_weather(history,source,state):
    while True:
        try:
            result = await weather.refresh(history,source)
            state["reports"]["weather"] = result["status"]
        except Exception:
            state["reports"]["weather"] = "Weather unavailable"
        await asyncio.sleep(weather.next_refresh())


async def collect(service,account,history,state,success):
    delay=60
    renewal=False
    last_report=0
    while True:
        task=weather_task=None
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
                        src=source_key(service,account[0],key)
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
                    state["_zone2"]=row.get("has_zone2")
                    if service=="Home":
                        if weather_task is None:
                            weather_task=asyncio.create_task(city_weather(history,src,state))
                        if task is None or task.done():
                            live=not last_report or time.monotonic()-last_report>=300
                            task=asyncio.create_task(supplement(client,key,history,src,state,live,not last_report))
                            if live:
                                last_report=time.monotonic()
                    await asyncio.sleep(60)
        except Exception as exc:
            code=http_status(exc)
            auth="Authentication" in type(exc).__name__ or code in (401,403)
            if code==429: delay=max(delay,900)
            if auth and ("src" not in state or renewal):
                state["status"]="Sign-in failed. Reconnect locally."
                return
            renewal=auth
            state["status"]=f"{diagnostic(exc)} · retry in {delay}s"
        finally:
            for worker in (task,weather_task):
                if worker:
                    worker.cancel()
                    await asyncio.gather(worker,return_exceptions=True)
        await asyncio.sleep(delay)
        delay=min(delay*2,1800)
