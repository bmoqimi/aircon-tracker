"""Local QR setup for a read-only Xiaomi Home Bluetooth sensor worker."""
import asyncio
from contextlib import closing
import io
import json
import logging
import hashlib
from datetime import datetime, timezone
from pathlib import Path
import re
import tempfile
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler

from aiohttp import web
import bedroom
from reader_session import SessionFile, remember, forget
from history import DAYS, History, ROOT, reversed_pair
from weather import match_source, _LocalOnly

HOST = "127.0.0.1:18793"
REGIONS = {"de": "https://de.api.io.mi.com/app", "cn": "https://api.mijia.tech/app"}
PROPS = {"temperature": "4100", "humidity": "4102"}
LIMIT = 50


def active_source(h):
    url = f"http://127.0.0.1:18793/data?service=Home&from={int(time.time())-600}"
    with build_opener(ProxyHandler({}), _LocalOnly()).open(url, timeout=5) as response:
        data = json.load(response)
    src = match_source(h, data)
    if not 0 <= time.time()-data["rows"][-1]["t"] <= 180:
        raise ValueError("Home stale")
    return src


def sensors(devices):
    result = []
    for d in devices:
        if not isinstance(d,dict):
            continue
        model, did, name = d.get("model"), d.get("did"), d.get("name")
        if not isinstance(did,str) or not did.startswith("blt.") or not isinstance(name,str):
            continue
        if not isinstance(model,str) or not re.fullmatch(r"[a-z0-9_-]+\.sensor_ht\.[a-z0-9_-]+",model):
            continue
        if not any(prev[0] == did for prev in result):
            result.append((did, name[:64], model))
    return result


class FormatError(ValueError):
    pass


def page(client, device, placement, field, end, now):
    key = PROPS[field]
    start = now - DAYS*86400
    values = client._request("/user/get_user_device_data", dict(
        did=device, key=key, type="prop", time_end=end, limit=LIMIT))
    if not isinstance(values,list):
        raise FormatError("expected history list")
    pending=[]
    for r in values:
        if not isinstance(r,dict) or r.get("did",device)!=device or str(r.get("key",key))!=key:
            continue
        t = r.get("time")
        if not isinstance(t,(str,int)) or not str(t).isdigit():
            continue
        t=int(t)
        if 10**12<=t<10**13:
            t//=1000
        if t<=end:
            pending.append((t,r.get("value")))
    if values and not pending:
        raise FormatError("unmatched property or timestamp")
    pending=[r for r in pending if r[0]>=start]
    if not pending:
        return [],None
    # Keep decoding independent of the long-lived QR session. Only values cross
    # this boundary, never the API client, credentials or device identifiers.
    output=subprocess.run([sys.executable,"-I",str(Path(__file__).with_name("xiaomi_values.py"))],
        input=json.dumps([field,[v for _,v in pending]]),text=True,capture_output=True,
        check=True,timeout=10)
    decoded=json.loads(output.stdout)
    lo,hi=bedroom.LIMITS[field]
    rows=[]
    for (t,_),v in zip(pending,decoded,strict=True):
        if type(v) in (float,int) and lo<=v<=hi:
            rows.append({"placement":placement,"t":t,field:v})
    if not rows:
        sample=pending[0][1]
        shape=type(sample).__name__
        if isinstance(sample,(str,list,dict)):
            shape+=f" length {len(sample)}"
        raise FormatError("unsupported measurement "+shape)
    cursor=min(t for t,_ in pending)-1
    return rows, cursor if cursor>=start else None


def new_client(region):
    from mijiaAPI import mijiaAPI
    class Session(mijiaAPI):
        def _save_auth_data(self):
            # Do not let the package create its default plaintext session file.
            return None

        def _request(self, uri, data, refresh_token=False):
            # Do not request notification status as a session health check.
            if uri not in ("/user/get_user_device_data","/v2/homeroom/gethome_merged","/home/home_device_list"):
                raise ValueError("Unexpected Xiaomi API operation")
            return super()._request(uri,data,refresh_token=False)

        def _init_session(self):
            super()._init_session()
            if region=="de":
                self.session.headers["Cookie"] += ";userId="+str(self.auth_data["userId"])
            request=self.session.request
            def bounded(*args,**kw):
                kw.setdefault("timeout",25)
                return request(*args,**kw)
            self.session.request=bounded

    with tempfile.TemporaryDirectory() as d:
        client=Session(str(Path(d)/"unused.json"))
    # Windows may return English_United Kingdom instead of an API locale.
    if not re.fullmatch(r"[a-z]{2}_[A-Z]{2}",client.locale):
        client.locale="en_GB" if region=="de" else "zh_CN"
        client.service_login_url=client.service_login_url.split("&_locale=",1)[0]+"&_locale="+client.locale
    client.api_base_url=REGIONS[region]
    # io.mi.com requires a login for its own service, unlike api.mijia.tech.
    if region=="de":
        client.service_login_url=client.service_login_url.replace("sid=mijia&","sid=xiaomiio&")
    return client


def qr_start(region):
    import qrcode
    client=new_client(region)
    request=client._get_qr_login_data()
    b=io.BytesIO()
    qrcode.make(request["loginUrl"]).save(b,format="PNG")
    return client,request,b.getvalue()


def qr_finish(client,request):
    client._complete_qr_login(request)
    return None


def save_connection(state):
    if not state.get("remember"):
        return
    auth=state["client"].auth_data
    # Keep only the device-service session. No account-wide or QR credentials.
    fields=("userId","cUserId","serviceToken","ssecurity","ua","deviceId","expireTime")
    remember(state,dict(region=state["region"],auth={k:auth[k] for k in fields if k in auth},
                        devices=state.get("saved_pair"),source=state.get("source")))


async def restore_pair(state,devices,source):
    if (set(devices)!=set(bedroom.POSITIONS) or len(set(devices.values()))!=2
            or not all(isinstance(d,str) and d.startswith("blt.") for d in devices.values())):
        state["message"]="Invalid saved sensor assignment. Disconnect and sign in again."
        return
    while True:
        try:
            current=await asyncio.to_thread(active_check)
            if current!=source:
                state["message"]="Home account changed. Disconnect and sign in again."
                return
            archive=History()
            with closing(archive.db):
                try:
                    bind(archive,current,devices,None)
                    state["reversed"]=reversed_pair(archive.db,current)
                except ValueError:
                    state["message"]="Saved sensors differ from the archive. Check the assignment."
                    return
            break
        except Exception:
            state["message"]="Waiting for three fresh Home polls before resuming."
            await asyncio.sleep(30)
    state.update(source=source,saved_pair=devices,paired=True,message="Resuming selected sensors.")
    await monitor(state,devices,source)


def restore(state):
    try:
        data=state["store"].load()
        if not data:
            return
        region=data["region"]
        client=new_client(region)
        client.auth_data=data["auth"]
        if client.auth_data.get("expireTime",float("inf"))<=time.time()*1000:
            raise ValueError()
        client._init_session()
        state.update(client=client,region=region,remember=True,storage="Restored for this Windows user.")
        if data.get("devices") and data.get("source"):
            state["task"]=asyncio.create_task(restore_pair(state,data["devices"],data["source"]))
        else:
            state["task"]=asyncio.create_task(discover(state))
    except Exception:
        state["message"]="Saved sign-in expired or unavailable. Sign in again."


def bind(h,src,devices,verified):
    # Prevent silent reassignment of existing time series after a new QR login.
    fingerprint=hashlib.sha256(json.dumps(devices,sort_keys=True).encode()).hexdigest()
    with h.db:
        h.db.execute("CREATE TABLE IF NOT EXISTS bedroom_binding (src TEXT PRIMARY KEY, digest TEXT)")
        h.db.execute("INSERT OR IGNORE INTO bedroom_binding VALUES(?,?)",(src,fingerprint))
        if h.db.execute("SELECT digest FROM bedroom_binding WHERE src=?",(src,)).fetchone()[0]!=fingerprint:
            raise ValueError("Sensor assignment changed")
    if verified is not None:
        placement(h,src,verified)


def placement(h,src,verified):
    stamp=datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    h.series(src,"xiaomi_placement_verified",[dict(time=stamp,value=int(verified))])


async def monitor(state,devices,src):
    # The initial page gets the latest readings. Interleave older pages with live refreshes.
    next_live,older={},{}
    errors=0
    h=History()
    with closing(h.db):
        while True:
            try:
                now=int(time.time())
                if await asyncio.to_thread(active_check)!=src:
                    state["message"]="Home account changed. Reconnect to continue."
                    return
                tasks=[(pos,field) for pos in devices for field in PROPS]
                job=next((k for k in tasks if next_live.get(k,0)<=now),None)
                live=job is not None
                if not live:
                    job=next((k for k in older if older.get(k)),None)
                if job is None:
                    await asyncio.sleep(10)
                    continue
                pos,field=job
                end=now if live else older[job]
                try:
                    rows,cursor=await asyncio.to_thread(page,state["client"],devices[pos],pos,field,end,now)
                except Exception:
                    if live:
                        next_live[job]=now+300
                    elif job in older:
                        older[job]=older.pop(job)
                    raise
                count=bedroom.store(h,src,rows,now=now)
                state["written"]+=count
                if live:
                    next_live[job]=now+120
                    physical=({"ceiling":"floor","floor":"ceiling"}[pos] if state.get("reversed") else pos)
                    state["readings"][physical+" "+field]=max((r["t"] for r in rows),default=None)
                if not live or job not in older:
                    older.pop(job,None)
                    older[job]=cursor
                errors=0
                state["message"]="Polling the gateway. Missing or unsupported readings stay blank."
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                errors+=1
                state["message"]=f"Read delayed ({reason(exc)}). Check device compatibility, region and Home collector."
                await asyncio.sleep(min(1800,30*2**min(6,errors-1)))


def active_check():
    if not (ROOT/"tracker.sqlite").exists():
        raise ValueError("Home must be running")
    h=History()
    with closing(h.db):
        return active_source(h)


def reason(exc):
    if isinstance(exc,FormatError):
        return str(exc)
    if type(exc).__name__ in ("APIError","LoginError"):
        code=re.match(r"code: (-?[0-9]{1,10}),",str(exc))
        if code:
            return "Xiaomi code "+code[1]
    if isinstance(exc,TimeoutError):
        return "Timeout"
    if isinstance(exc,KeyError):
        return "Incomplete response"
    return type(exc).__name__ if type(exc).__name__ in (
        "ConnectionError","ReadTimeout","SSLError","JSONDecodeError","ValueError") else "Unexpected response"


async def discover(state):
    state.update(found=[],message="Sign-in approved. Looking for Bluetooth thermometers.")
    try:
        devices=await asyncio.wait_for(asyncio.to_thread(state["client"].get_devices_list),60)
        found=sensors(devices)
        state.update(found=found,message="Choose the two sensor names below." if len(found)>1
                     else f"Sign-in approved. Found {len(found)} compatible monitors among {len(devices)} devices. Check the region and gateway.")
        if state.get("auto_pair") and (devices_by_name:=named_pair(found)):
            try:
                await start_monitor(state,devices_by_name,None)
            except web.HTTPException:
                state["message"]="Signed in. Check the Home feed and saved sensor assignment before collecting."
    except Exception as exc:
        state["message"]=f"Sign-in approved, but device discovery failed ({reason(exc)}). Retry discovery or disconnect to change region."


async def authenticate(state,region):
    stage="Requesting QR"
    try:
        client,request,state["png"]=await asyncio.wait_for(asyncio.to_thread(qr_start,region),40)
        state["message"]="Scan inside the signed-in Xiaomi Home app. Approve only the sign-in you requested."
        stage="Completing QR sign-in"
        await asyncio.wait_for(asyncio.to_thread(qr_finish,client,request),125)
        state["client"]=client
        save_connection(state)
    except Exception as exc:
        state["message"]=f"{stage} failed ({reason(exc)}). Request a fresh QR."
        return
    finally:
        state["png"]=None
    await discover(state)


def named_pair(found):
    selected={}
    for pos in bedroom.POSITIONS:
        matches=[did for did,name,_ in found if name.strip().casefold() in (pos,{"ceiling":"heater","floor":"further"}[pos])]
        if len(matches)!=1:
            return None
        selected[pos]=matches[0]
    return selected if len(set(selected.values()))==2 else None


async def start_monitor(state,devices,verified):
    try:
        src=await asyncio.to_thread(active_check)
    except Exception:
        raise web.HTTPServiceUnavailable()
    archive=History()
    with closing(archive.db):
        try:
            # New selections use physical positions. Resume always uses archived IDs.
            state["reversed"]=reversed_pair(archive.db,src)
            if state["reversed"]:
                devices={"ceiling":devices["floor"],"floor":devices["ceiling"]}
            bind(archive,src,devices,verified)
        except ValueError:
            raise web.HTTPUnprocessableEntity()
    state.update(source=src,paired=True,saved_pair=devices,message="Reading selected sensors…")
    save_connection(state)
    state["task"]=asyncio.create_task(monitor(state,devices,src))


def create(store=None):
    state={"message":"Ready for local sign-in.","png":None,"found":[],"written":0,"readings":{},"store":store}
    @web.middleware
    async def guard(req,handler):
        if req.host!=HOST or req.remote!="127.0.0.1":
            raise web.HTTPForbidden()
        if req.method=="POST" and req.headers.get("Origin")!="http://"+HOST:
            raise web.HTTPForbidden()
        res=await handler(req)
        res.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer",
            "X-Frame-Options":"DENY","Cross-Origin-Resource-Policy":"same-origin",
            "Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"})
        return res
    app=web.Application(middlewares=[guard],client_max_size=1024)
    async def index(req):
        return web.Response(text=Path(__file__).with_name("xiaomi.html").read_text("utf8"),content_type="text/html")
    async def status(req):
        busy=state.get("task") and not state["task"].done()
        return web.json_response(dict(signed_in="client" in state,message=state["message"],qr=bool(state["png"]),busy=bool(busy),
            paired=state.get("paired",False),devices=[dict(name=n,model=m) for _,n,m in state["found"]],
            physical_positions=True,written=state["written"],readings=state["readings"],storage=state.get("storage","")))
    async def image(req):
        if not state["png"]:
            raise web.HTTPNotFound()
        return web.Response(body=state["png"],content_type="image/png")
    lock=asyncio.Lock()
    async def action(req):
        data=await req.post()
        async with lock:
            return await handle(req.path.rsplit("/",1)[-1],data)
    async def handle(op,data):
        task=state.get("task")
        if op=="disconnect":
            if not forget(state):
                return web.json_response({"ok":False})
            if task:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
            client=state.pop("client",None)
            if client and hasattr(client,"session"):
                client.session.close()
            state.clear()
            state.update(store=store,found=[],paired=False,png=None,message="Disconnected.",written=0,readings={})
        elif op=="placement":
            if not state.get("paired") or not task or task.done():
                raise web.HTTPConflict()
            h=History()
            with closing(h.db):
                placement(h,state["source"],data.get("placement")=="yes")
            state["message"]="Placement updated starting now."
        elif task and not task.done():
            raise web.HTTPConflict()
        elif op=="discover":
            if "client" not in state or state["paired"]:
                raise web.HTTPConflict()
            state["task"]=asyncio.create_task(discover(state))
        elif op=="login":
            if "client" in state:
                raise web.HTTPConflict()
            region=data.get("region")
            if region not in REGIONS:
                raise web.HTTPBadRequest()
            if not forget(state):
                return web.json_response({"ok":False})
            state.update(region=region,remember=data.get("remember")=="yes",storage="")
            state.update(found=[],message="Requesting a Xiaomi QR code…",paired=False)
            state["auto_pair"]=data.get("auto_pair")=="yes"
            state["task"]=asyncio.create_task(authenticate(state,region))
        else:
            try:
                indices={p:int(data[p]) for p in bedroom.POSITIONS}
                if len(set(indices.values()))!=2 or min(indices.values())<0:
                    raise ValueError()
                devices={p:state["found"][i][0] for p,i in indices.items()}
            except (IndexError,ValueError,KeyError):
                raise web.HTTPBadRequest()
            await start_monitor(state,devices,data.get("placement")=="yes")
        return web.json_response({"ok":True})
    async def cleanup(app):
        if state.get("task"):
            state["task"].cancel()
            await asyncio.gather(state["task"],return_exceptions=True)
    async def startup(app):
        if store is not None:
            restore(state)
    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    app.add_routes([web.get("/",index),web.get("/status",status),web.get("/qr.png",image),
                    web.post("/login",action),web.post("/discover",action),web.post("/pair",action),web.post("/placement",action),web.post("/disconnect",action)])
    return app
