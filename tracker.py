"""Read-only tracker. Only the local browser can sign in or mark incidents."""
import asyncio, time, io, csv, os, ipaddress, sys, json
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from aiohttp import web, ClientSession, ClientTimeout
import collector, vault, signin, events, thermostat, event_worker
from history import History, DAYS

BASE=Path(__file__).resolve().parent
PORT=18793
HOST=f"127.0.0.1:{PORT}"
TZ=ZoneInfo("Europe/Madrid")
SERVICES={"Home":"MELCloud Home","Classic":"MELCloud"}


def monitor_info(folder):
    try:
        report=json.loads((folder/"health.json").read_text("utf8"))
        stamp=int(datetime.fromisoformat(report["checked"]).timestamp())
        storage=report.get("storage",{})
        return dict(checked=stamp,storage=storage.get("status"),
                    backup=storage.get("databases",{}).get("tracker",{}).get("backup_date"),
                    xiaomi=report.get("xiaomi"),smartlife=report.get("smartlife"),
                    lan=report.get("lan"),weather=report.get("weather"))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError):
        return None

def page(name):
    return web.Response(text=(BASE/name).read_text(encoding="utf-8-sig"),content_type="text/html")

async def mirror(history,state):
    # Bridge the original signed-in process without sharing its login.
    async with ClientSession(timeout=ClientTimeout(total=7)) as session:
        last=0
        while True:
            try:
                async with session.get("http://127.0.0.1:18791/data?service=Home",allow_redirects=False) as res:
                    data=await res.json()
                if data["source"]!="Home": return
                rows=[r for r in data["rows"] if r["t"]>last]
                if rows:
                    history.add("Live",rows)
                    last=max(r["t"] for r in rows)
                state["status"]=data["status"]
            except Exception:
                state["status"]="Original feed unavailable"
            await asyncio.sleep(20)

def create(history,bridge=False,lan=None,restore=True):
    states={}
    tasks={}
    @web.middleware
    async def guard(req,handler):
        local=req.host==HOST and req.remote=="127.0.0.1"
        if not local and (not lan or req.host!=f"{lan}:{PORT}" or req.method!="GET" or req.path not in ("/","/data","/history.csv")):
            raise web.HTTPForbidden()
        if req.method=="POST" and req.headers.get("Origin")!="http://"+HOST: raise web.HTTPForbidden()
        res=await handler(req)
        res.headers["Cache-Control"]="no-store"
        res.headers["X-Frame-Options"]="DENY"
        res.headers["Content-Security-Policy"]="default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'"
        return res
    app=web.Application(middlewares=[guard],client_max_size=16384)
    def start(name,pair,save):
        state=states[name]={"status":"Connecting","reports":{}}
        def success():
            if save:
                try:
                    vault.save(name,pair)
                    state["vault"]="Saved to Windows Credential Manager"
                except Exception: state["vault"]="Windows could not save this login"
        tasks[name]=asyncio.create_task(collector.collect(name,pair,history,state,success))
    async def archive(path):
        while True:
            try:
                await asyncio.to_thread(event_worker.refresh, path)
            except Exception:
                print("Event update delayed. Retrying in five minutes.", flush=True)
            await asyncio.sleep(300)

    async def boot(app):
        path=history.db.execute("PRAGMA database_list").fetchone()[2]
        if restore and path:
            tasks["archive"]=asyncio.create_task(archive(path))
        if bridge or history.db.execute("SELECT 1 FROM polls WHERE src='Live' LIMIT 1").fetchone():
            states["Live"]={"src":"Live","status":"Connecting","reports":{}}
            if bridge: tasks["Live"]=asyncio.create_task(mirror(history,states["Live"]))
            else: states["Live"]["status"]="Original feed archive"
        if restore:
            for name in SERVICES:
                try: pair=vault.load(name)
                except Exception:
                    states[name]={"status":"Credential Manager unavailable","reports":{}}
                    continue
                if pair: start(name,pair,False)
        yield
        for task in tasks.values(): task.cancel()
        await asyncio.gather(*tasks.values(),return_exceptions=True)
        history.db.close()
    app.cleanup_ctx.append(boot)
    async def index(req): return page("overview.html")
    async def js(req):
        return web.Response(content_type="application/javascript",text="""const f=document.getElementById('p');f.oninput=()=>document.getElementById('hint').textContent=f.value?'Password entered':'Password is empty';""")
    async def login(req):
        name=req.match_info["name"]
        if name not in SERVICES: raise web.HTTPNotFound()
        if req.method=="POST":
            if req.content_type!="application/x-www-form-urlencoded": raise web.HTTPBadRequest()
            form=await req.post()
            pair=(form.get("email","").strip(),form.get("password",""))
            if not all(pair): raise web.HTTPBadRequest(text="Both fields are required.")
            if name in tasks and not tasks[name].done(): raise web.HTTPConflict(text="Already connected or connecting.")
            start(name,pair,"save" in form)
            raise web.HTTPSeeOther("/?service="+name)
        if name in tasks and not tasks[name].done(): raise web.HTTPFound("/?service="+name)
        return web.Response(text=signin.PAGE.replace("SERVICE",SERVICES[name]).replace("SOURCE",name).replace("MESSAGE","Sign in for read-only monitoring."),content_type="text/html")
    async def mark(req):
        name=req.query.get("service","")
        if not states.get(name,{}).get("src"): raise web.HTTPBadRequest()
        history.mark(states[name]["src"],int(time.time()))
        return web.json_response({"ok":True})
    async def data(req):
        now=int(time.time())
        try:
            start=max(now-DAYS*86400,int(req.query.get("from",now-86400)))
            end=min(now,int(req.query.get("to",now)))
        except ValueError: raise web.HTTPBadRequest()
        if end<start: raise web.HTTPBadRequest()
        name=req.query.get("service") or next((k for k in SERVICES if k in tasks),next(iter(states),""))
        if name not in states: name=next(iter(states),"")
        state=states.get(name,{})
        rows,points,marks=history.read(state["src"],start,end) if "src" in state else ([],[],[])
        if req.path=="/history.csv":
            buf=io.StringIO()
            w=csv.writer(buf)
            keys=sorted(set().union(*(r.keys() for r in rows))-{"t"})
            w.writerow(["kind","Madrid","epoch","metric","reported_time","value",*keys])
            def local(t): return datetime.fromtimestamp(t,TZ).isoformat() if t else ""
            def safe(v): return "'"+v if isinstance(v,str) and v.lstrip().startswith(("=","+","-","@")) else v
            for r in rows: w.writerow(["poll",local(r["t"]),r["t"],"","","",*(safe(r.get(k)) for k in keys)])
            for r in points: w.writerow(["report",local(r["t"]),r["t"],r["metric"],r["stamp"],r["value"]])
            for t in marks: w.writerow(["cold air",local(t),t])
            return web.Response(text=buf.getvalue(),content_type="text/csv",headers={"Content-Disposition":"attachment; filename=ecodan.csv"})
        extra={}
        if "src" in state:
            marker=history.db.execute("SELECT t,value FROM reports WHERE src=? AND metric='xiaomi_placement_verified' AND t<? ORDER BY t DESC LIMIT 1",(state["src"],start)).fetchone()
            if marker:
                extra["placement"]=marker[1]==1
                extra["placement_time"]=marker[0]
        if req.query.get("analysis")=="1":
            if req.host==HOST and restore:
                extra["monitor"]=monitor_info(BASE/"private-data")
            context=[]
            if "src" in state:
                context=[dict(r) for r in history.db.execute(
                    "SELECT metric,t,value FROM reports WHERE src=? AND coalesce(t,received) BETWEEN ? AND ? AND metric GLOB 'weather_*' AND t IS NOT NULL",
                    (state["src"],start-3600,start-1))]
            if "placement" in extra:
                context.append(dict(metric="xiaomi_placement_verified",t=extra["placement_time"],value=int(extra["placement"])))
            extra["analysis"]=await asyncio.to_thread(events.analyze,rows,context+points,marks)
            if restore and req.host==HOST and name in SERVICES and "src" in state:
                try:
                    snap=await asyncio.to_thread(thermostat.latest)
                    if snap and snap.get("service")==name:
                        extra["thermostat"]=snap
                except Exception:
                    extra["thermostat_error"]=True
        return web.json_response(dict(**extra,source=name,services=list(states),rows=rows,points=points,marks=marks,
            status=state.get("status","Choose a service to sign in"),reports=state.get("reports",{}),vault=state.get("vault",""),
            local=req.host==HOST,active=name in tasks and not tasks[name].done(),start=start,end=end))
    app.add_routes([web.get("/",index),web.get("/input.js",js),web.get("/login/{name}",login),
        web.post("/login/{name}",login),web.post("/mark",mark),web.get("/data",data),web.get("/history.csv",data)])
    return app

def already_running():
    import urllib.request
    import json
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://{HOST}/data?from={int(time.time())-10}",timeout=2) as response:
            result=json.load(response)
            return isinstance(result,dict) and {"services","source","rows","marks","reports"} <= result.keys()
    except (OSError,ValueError):
        return False

if __name__=="__main__":
    if already_running():
        print(f"Tracker already running at http://{HOST}/")
        sys.exit(0)
    lan=os.getenv("ECODAN_LAN")
    if lan and not any(ipaddress.ip_address(lan) in ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")):
        sys.exit("Use a private LAN IPv4 address.")
    web.run_app(create(History(),"--bridge" in sys.argv,lan),host=["127.0.0.1"]+([lan] if lan else []),port=PORT,access_log=None)
