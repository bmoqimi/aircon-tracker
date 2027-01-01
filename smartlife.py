"""Local Smart Life reader. Only the selected thermostat is polled."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import io
import logging
from pathlib import Path
import re
import time

from aiohttp import web
from beca_values import decode
from draught import Guard
from history import History
from xiaomi_gateway import active_check
from reader_session import SessionFile, remember, forget

HOST = "127.0.0.1:18793"
# Public Tuya device-sharing registration used by Home Assistant.
CLIENT = "HA_3y9q4ak7g4ephrvke"


def request_qr(code):
    from tuya_sharing import LoginControl
    import qrcode
    login = LoginControl()
    reply = login.qr_code(CLIENT, "haauthorize", code)
    if not reply.get("success"):
        raise ValueError()
    token = reply["result"]["qrcode"]
    buf = io.BytesIO()
    qrcode.make("tuyaSmart--qrLogin?token="+token).save(buf, format="PNG")
    return (login, token, code), buf.getvalue()


def finish(pending):
    from tuya_sharing.customerapi import CustomerApi, CustomerTokenInfo
    login, token, code = pending
    ok, result = login.login_result(token, CLIENT, code)
    if not ok:
        return None
    endpoint = result["endpoint"].rstrip("/")
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+", endpoint):
        raise ValueError()
    return CustomerApi(CustomerTokenInfo(result), CLIENT, code, endpoint, None)


def get(api, path, params=None):
    response = api.get(path, params)
    if response.get("success") is not True:
        raise ValueError()
    return response["result"]


def discover(api):
    found = {}
    for home in get(api, "/v1.0/m/life/users/homes"):
        for device in get(api, "/v1.0/m/life/ha/home/devices", {"homeId": str(home["ownerId"])}):
            key = device.get("id","")
            if not re.fullmatch("[a-zA-Z0-9_-]{1,128}",key):
                continue
            category = device.get("category","")
            codes = {s.get("code") for s in device.get("status") or []}
            if category not in ("wk","wkf","kt","ktkzq","qn") and not codes.intersection({"temp_set","temp_set_f"}):
                continue
            name = str(device.get("name") or "Thermostat")[:64]
            found[key] = (name, category, device.get("online") is True)
    return list(found.items())


def sample(api, key, schema):
    devices = get(api, "/v1.0/m/life/ha/devices/detail", {"devIds":key})
    if len(devices)!=1 or devices[0].get("id")!=key:
        raise ValueError()
    item = devices[0]
    if type(item.get("online")) is not bool:
        raise ValueError()
    if not item["online"]:
        return {"beca_online":0}
    if not schema:
        spec = get(api, f"/v1.1/m/life/{key}/specifications")
        schema.update({r["code"]:r for r in spec.get("status") or []})
    values = {s["code"]:s.get("value") for s in item.get("status") or []}
    return {"beca_online":1, **decode(values,schema)}


def record(history, source, key, values, t):
    stamp = datetime.fromtimestamp(t,timezone.utc).isoformat()
    fingerprint = hashlib.sha256(key.encode()).hexdigest()
    with history.db:
        history.db.execute("""CREATE TABLE IF NOT EXISTS room_devices
            (src TEXT,room TEXT,role TEXT,since INTEGER,digest TEXT,
             PRIMARY KEY(src,room,role,since))""")
        last = history.db.execute("""SELECT digest FROM room_devices WHERE src=?
            AND room='bedroom' AND role='fan_coil' ORDER BY since DESC LIMIT 1""",(source,)).fetchone()
        if not last or last[0]!=fingerprint:
            history.db.execute("INSERT INTO room_devices VALUES(?,?,?,?,?)",
                (source,"bedroom","fan_coil",t,fingerprint))
        history.db.executemany("INSERT INTO reports VALUES(?,?,?,?,?,?)",
            [(source,k,stamp,t,v,t) for k,v in values.items()])


async def poll(state, key, source):
    schema = {}
    wake = state["wake"] = asyncio.Event()
    protection = state["protection"] = Guard(key,source)
    lock = state.setdefault("control_lock", asyncio.Lock())
    while True:
        async with lock:
            try:
                pending = bool(protection.plan)
                if pending:
                    # Restoring a saved target must not depend on MELCloud or recording.
                    await asyncio.to_thread(protection.recover,state["api"])
                if await asyncio.to_thread(active_check)!=source:
                    if protection.plan:
                        raise ValueError()
                    protection.reset("Disabled. Home changed.")
                    state["message"]="Home account changed. Stop recording and select the thermostat again."
                    return
                values = await asyncio.to_thread(sample,state["api"],key,schema)
                if protection.plan and values.get("beca_power") == 0:
                    protection.cancel("Manual power off observed. Check target when you turn it on.")
                t = int(time.time())
                archive = History()
                with closing(archive.db):
                    record(archive,source,key,values,t)
                if not pending:
                    await asyncio.to_thread(protection.tick,state["api"],values)
                message = ("Thermostat offline. Checking every two minutes." if not values["beca_online"]
                           else f"Online. Recorded {len(values)-1} verified fields.")
                state.update(message=message, last=t)
            except Exception:
                if protection.armed:
                    protection.reset("Disabled after a read failure.")
                state["message"]=("Recovery pending. Retrying Smart Life in 30 seconds."
                                  if protection.plan else "Read delayed. Check Smart Life and the Home feed. Retrying in two minutes.")
        delay = 120
        if protection.plan:
            remaining = protection.plan["due"]-time.time()
            delay = min(30,max(1,remaining)) if remaining > 0 else 30
        try:
            await asyncio.wait_for(wake.wait(), timeout=delay)
        except asyncio.TimeoutError:
            pass
        wake.clear()


def save_connection(state):
    if not state.get("remember"):
        return
    api=state["api"]
    info=api.token_info
    remember(state,dict(endpoint=api.endpoint,code=api.user_code,
        token=dict(t=info.expire_time,expire_time=0,uid=info.uid,
                   access_token=info.access_token,refresh_token=info.refresh_token),
        key=state.get("saved_key"),source=state.get("source")))


class Rotation:
    """Persist SDK rotation on the event loop only while still connected."""
    def __init__(self,state):
        self.state=state
        self.loop=asyncio.get_running_loop()

    def update_token(self,info):
        self.loop.call_soon_threadsafe(self.changed)

    def changed(self):
        if getattr(self.state.get("api"),"token_listener",None) is self:
            save_connection(self.state)


async def resume(state):
    try:
        key=state.get("saved_key")
        while True:
            try:
                state["devices"]=await asyncio.to_thread(discover,state["api"])
                break
            except Exception:
                if not key:
                    raise
                state["message"]="Smart Life discovery delayed. Retrying in two minutes. Disconnect to link again."
                await asyncio.sleep(120)
        if not key:
            state["message"]="Smart Life restored. Choose a thermostat or refresh after adding it."
            return
        for i,(did,_) in enumerate(state["devices"]):
            if did==key:
                state.update(selected=i,message="Waiting for fresh Home polls.")
                await poll(state,key,state["source"])
                return
        state["message"]="Saved thermostat unavailable. Refresh or choose a replacement."
    except Exception:
        state["message"]="Restore delayed. Retry refresh or disconnect and link again."
    finally:
        state.pop("task",None)


def restore(state):
    try:
        data=state["store"].load()
        if not data:
            return
        from tuya_sharing.customerapi import CustomerApi, CustomerTokenInfo
        api=CustomerApi(CustomerTokenInfo(data["token"]),CLIENT,data["code"],data["endpoint"],Rotation(state))
        state.update(api=api,remember=True,storage="Restored for this Windows user.",
                     message="Checking saved connection.",saved_key=data["key"],source=data["source"])
        state["task"]=asyncio.create_task(resume(state))
    except Exception:
        state["message"]="Windows could not restore this connection. Please link again."


def create(store=None):
    state = {"devices":[], "message":"Ready to link Smart Life.","store":store}
    lock = state["control_lock"] = asyncio.Lock()

    @web.middleware
    async def guard(req, handler):
        if req.host!=HOST or req.remote!="127.0.0.1":
            raise web.HTTPForbidden()
        if req.method=="POST" and req.headers.get("Origin")!="http://"+HOST:
            raise web.HTTPForbidden()
        res = await handler(req)
        res.headers.update({"Cache-Control":"no-store","Referrer-Policy":"no-referrer",
            "Content-Security-Policy":"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"})
        return res

    async def index(req):
        return web.Response(text=Path(__file__).with_name("smartlife.html").read_text("utf8"),content_type="text/html")

    async def status(req):
        return web.json_response(dict(linked="api" in state,qr="png" in state,
            devices=[list(d) for _,d in state["devices"]],message=state["message"],
            selected=state.get("selected"),last=state.get("last"),storage=state.get("storage",""),
            protection=state["protection"].status() if "protection" in state else None,
            restoring="task" in state and "selected" not in state))

    async def image(req):
        if "png" not in state:
            raise web.HTTPNotFound()
        return web.Response(body=state["png"],content_type="image/png")

    async def stop():
        if task:=state.pop("task",None):
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        state.pop("protection",None)
        state.pop("selected",None)
        state.pop("last",None)

    async def action(req):
        form = await req.post()
        async with lock:
            op = req.match_info["op"]
            try:
                if op in ("test-pause","arm","disarm"):
                    control = state.get("protection")
                    if not control or not state.get("task") or state["task"].done():
                        raise web.HTTPConflict()
                    if op != "disarm" and (control.plan or form.get("nonce") != control.nonce or
                            form.get("confirm") != "BAC-3000ALW" or
                            (op == "arm" and (not control.tested or control.armed)) or
                            (op == "test-pause" and control.tested)):
                        raise web.HTTPConflict()
                    try:
                        await asyncio.to_thread(control.action,state["api"],op)
                    finally:
                        state["wake"].set()
                elif op=="disconnect":
                    if "protection" in state:
                        state["protection"].cancel("Disconnected. Check target manually.")
                    if not forget(state):
                        return await status(req)
                    state["remember"]=False
                    await stop()
                    state.clear()
                    state.update(control_lock=lock,devices=[],message="Local connection closed.",store=store)
                elif op=="qr" and "api" not in state:
                    code=form.get("code","").strip()
                    if not re.fullmatch("[a-zA-Z0-9_-]{4,64}",code):
                        raise web.HTTPBadRequest()
                    if not forget(state):
                        return await status(req)
                    state.update(remember=form.get("remember")=="yes",storage="")
                    state["pending"],state["png"]=await asyncio.to_thread(request_qr,code)
                    state["message"]="Scan in Smart Life, approve, then check approval below."
                elif op=="check" and "pending" in state:
                    api=await asyncio.to_thread(finish,state["pending"])
                    if api is None:
                        state["message"]="Approval pending or expired. Approve on your phone or request a new QR."
                    else:
                        state["api"]=api
                        if state["remember"]:
                            api.token_listener=Rotation(state)
                            save_connection(state)
                        del state["pending"],state["png"]
                        op="refresh"
                elif op=="stop" and "api" in state:
                    if "protection" in state:
                        state["protection"].cancel("Recording stopped. Check target manually.")
                    await stop()
                    state.update(saved_key=None,source=None)
                    save_connection(state)
                    state["message"]="Recording stopped. Refresh to find a replacement."
                elif op=="select" and "api" in state and "task" not in state:
                    i=int(form.get("index","-1"))
                    if not 0<=i<len(state["devices"]):
                        raise web.HTTPBadRequest()
                    source=await asyncio.to_thread(active_check)
                    state.update(selected=i,message="Checking thermostat…")
                    state.update(saved_key=state["devices"][i][0],source=source)
                    save_connection(state)
                    state["task"]=asyncio.create_task(poll(state,state["saved_key"],source))
                elif op!="refresh":
                    raise web.HTTPConflict()
                if op=="refresh":
                    if "api" not in state or "task" in state:
                        raise web.HTTPConflict()
                    state["devices"]=await asyncio.to_thread(discover,state["api"])
                    state["message"]=("Choose the bedroom fan-coil thermostat." if state["devices"] else
                                      "Account linked. Add the replacement in Smart Life, then refresh here.")
            except web.HTTPException:
                raise
            except Exception:
                state["message"]={"qr":"QR request failed. Check your Smart Life User Code.",
                    "select":"Check that the Home feed is active and try again.",
                    "refresh":"Discovery failed. The connection is retained. Retry refresh.",
                    "check":"Could not confirm approval. Retry or request a new QR."}.get(op,"Check the device and protection status before proceeding.")
            return await status(req)

    async def cleanup(app):
        await stop()

    app=web.Application(middlewares=[guard],client_max_size=1024)
    async def startup(app):
        if store is not None:
            restore(state)
    app.on_startup.append(startup)
    app.on_cleanup.append(cleanup)
    app.add_routes([web.get("/",index),web.get("/status",status),web.get("/qr.png",image),
                    web.post("/{op}",action)])
    return app
