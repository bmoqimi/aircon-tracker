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
from history import History
from xiaomi_gateway import active_check

HOST = "127.0.0.1:18797"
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
    while True:
        try:
            if await asyncio.to_thread(active_check)!=source:
                state["message"]="Home account changed. Stop recording and select the thermostat again."
                return
            values = await asyncio.to_thread(sample,state["api"],key,schema)
            t = int(time.time())
            archive = History()
            with closing(archive.db):
                record(archive,source,key,values,t)
            message = ("Thermostat offline. Checking every two minutes." if not values["beca_online"]
                       else f"Online. Recorded {len(values)-1} verified fields.")
            state.update(message=message, last=t)
        except Exception:
            state["message"]="Read delayed. Check Smart Life and the Home feed. Retrying in two minutes."
        await asyncio.sleep(120)


def create():
    state = {"devices":[], "message":"Ready to link Smart Life."}
    lock = asyncio.Lock()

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
            selected=state.get("selected"),last=state.get("last")))

    async def image(req):
        if "png" not in state:
            raise web.HTTPNotFound()
        return web.Response(body=state["png"],content_type="image/png")

    async def stop():
        if task:=state.pop("task",None):
            task.cancel()
            await asyncio.gather(task,return_exceptions=True)
        state.pop("selected",None)
        state.pop("last",None)

    async def action(req):
        form = await req.post()
        async with lock:
            op = req.match_info["op"]
            try:
                if op=="disconnect":
                    await stop()
                    state.clear()
                    state.update(devices=[],message="Local connection closed.")
                elif op=="qr" and "api" not in state:
                    code=form.get("code","").strip()
                    if not re.fullmatch("[a-zA-Z0-9_-]{4,64}",code):
                        raise web.HTTPBadRequest()
                    state["pending"],state["png"]=await asyncio.to_thread(request_qr,code)
                    state["message"]="Scan in Smart Life, approve, then check approval below."
                elif op=="check" and "pending" in state:
                    api=await asyncio.to_thread(finish,state["pending"])
                    if api is None:
                        state["message"]="Approval pending or expired. Approve on your phone or request a new QR."
                    else:
                        state["api"]=api
                        del state["pending"],state["png"]
                        op="refresh"
                elif op=="stop" and "api" in state:
                    await stop()
                    state["message"]="Recording stopped. Refresh to find a replacement."
                elif op=="select" and "api" in state and "task" not in state:
                    i=int(form.get("index","-1"))
                    if not 0<=i<len(state["devices"]):
                        raise web.HTTPBadRequest()
                    source=await asyncio.to_thread(active_check)
                    state.update(selected=i,message="Checking thermostat…")
                    state["task"]=asyncio.create_task(poll(state,state["devices"][i][0],source))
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
                    "check":"Could not confirm approval. Retry or request a new QR."}.get(op,"Please retry.")
            return await status(req)

    async def cleanup(app):
        await stop()

    app=web.Application(middlewares=[guard],client_max_size=1024)
    app.on_cleanup.append(cleanup)
    app.add_routes([web.get("/",index),web.get("/status",status),web.get("/qr.png",image),
                    web.post("/{op}",action)])
    return app


if __name__=="__main__":
    logging.disable(logging.CRITICAL)
    web.run_app(create(),host="127.0.0.1",port=18797,access_log=None,print=None)
