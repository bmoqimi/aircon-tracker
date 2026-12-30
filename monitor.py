import sys, warnings
import asyncio, csv, getpass, hashlib, io, ipaddress, math, os, socket, sqlite3, time
from pathlib import Path
from datetime import datetime
from aiohttp import web, ClientSession, ClientTimeout

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("LOCALAPPDATA", str(ROOT))) / "EcodanMonitor"
FIELDS = "tank target flow return_water room outdoor flag".split()
CLASSIC = {"heat_water":"Hot water","heat_zones":"Space heating","defrost":"Possible defrost",
           "legionella":"Legionella","idle":"Idle","cool":"Cooling","standby":"Standby"}
HOME = {"Heating":"Space heating","Heat":"Space heating","HeatZones":"Space heating",
        "HotWater":"Hot water","FreezeStat":"Freeze protection","Stop":"Idle",
        "Cool":"Cooling","Cooling":"Cooling","LegionellaPrevention":"Legionella"}

def number(v):
    try:
        x = float(v)
        if math.isfinite(x) and -60 <= x <= 110:
            return round(x, 2)
    except (ValueError,TypeError):
        pass

def reading(mode, get):
    keys = "TankWaterTemperature SetTankWaterTemperature FlowTemperature ReturnTemperature RoomTemperatureZone1 OutdoorTemperature DefrostMode"
    vals = [number(get(k)) for k in keys.split()]
    if vals[-1] == 2 and mode in ("Space heating","Idle","Unknown","Standby"):
        mode = "Possible defrost"
    return (mode,*vals)

def classic(unit):
    def get(k):
        x = unit.get_state_prop(k)
        return x if x is not None or k == "DefrostMode" else unit.get_device_prop(k)
    return reading(CLASSIC.get(unit.status,"Unknown"), get)

def home(unit):
    mode = HOME.get(unit.operation_mode,"Unknown")
    return reading(mode,unit.settings.get)

def sample(t):
    m = (t//60)%180
    d = 13*math.exp(-((m-102)/4)**2)
    mode = "Hot water" if m<25 else "Possible defrost" if 99<=m<106 else "Space heating"
    f = 37+math.sin(m/8)-d if m>=25 else 46+m*.32
    return (mode,round(40+m*.4 if m<25 else 50-(m-25)/15.5,1),50,
            round(f,1),round(f-4+d*.48,1),21,6,2 if d>6 else 0)

def database(name):
    DATA.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(DATA/(name+".sqlite"))
    db.row_factory=sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS samples(t INTEGER PRIMARY KEY,mode TEXT,tank,target,flow,return_water,room,outdoor,flag)")
    return db

def record(db,t,r):
    with db:
        db.execute("INSERT OR REPLACE INTO samples VALUES(?,?,?,?,?,?,?,?,?)",(t,*r))
        db.execute("DELETE FROM samples WHERE t < ?",(t-30*86400,))

async def monitor(state,service,credentials):
    if service=="Demo":
        db=database("demo")
        state["db"]=db
        now=int(time.time())
        with db:
            db.execute("DELETE FROM samples")
            db.executemany("INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)",((t,*sample(t)) for t in range(now-86400,now,60)))
        while True:
            t=int(time.time())
            record(db,t,sample(t))
            state["status"]="Simulated data"
            await asyncio.sleep(60)
    import pymelcloud
    from aiomelcloudhome import MELCloudHome
    email,password=credentials
    delay=60
    last_stamp=None
    while True:
        try:
            async with ClientSession(timeout=ClientTimeout(total=40)) as session:
                if service=="Classic":
                    token=await pymelcloud.login(email,password,session)
                    devices=await pymelcloud.get_devices(token,session)
                    units=devices[pymelcloud.DEVICE_TYPE_ATW]
                    async def fetch():
                        for unit in units:
                            await unit.update()
                            yield unit.device_id,classic(unit),unit.get_state_prop("LastCommunication")
                else:
                    client=MELCloudHome(username=email,password=password,session=session)
                    async def fetch():
                        ctx=await client.get_context()
                        for b in ctx.buildings:
                            for unit in b.air_to_water_units:
                                yield unit.id,home(unit),unit.settings.get("LastCommunication")
                while True:
                    async with asyncio.timeout(90):
                        rows=[r async for r in fetch()]
                    if len(rows)!=1:
                        state["status"]=f"Found {len(rows)} air-to-water units. Requires exactly one per service."
                        return
                    key,r,stamp=rows[0]
                    if not state.get("db"):
                        name=hashlib.sha256(f"{service}/{email}/{key}".encode()).hexdigest()[:20]
                        state.update(db=database(name),key=key)
                    if state["key"]!=key:
                        state["status"]="Unit changed. Restart monitor."
                        return
                    if stamp and stamp==last_stamp:
                        state["status"]="No new device timestamp"
                    else:
                        record(state["db"],int(time.time()),r)
                        last_stamp=stamp
                        state["status"]="Cloud read OK" if stamp else "Cloud read · device time unknown"
                    delay=60
                    await asyncio.sleep(60)
        except Exception as exc:
            if (type(exc).__name__=="MelCloudHomeAuthenticationError"
                    or getattr(exc,"status",0) in (401,403)
                    or (service=="Classic" and isinstance(exc,AttributeError))):
                state["status"]="Sign-in failed. Check account and service, then reconnect."
                print(service,state["status"])
                return
            state["status"]=f"Read failed ({type(exc).__name__}). Retry in {delay}s"
            print(service,state["status"])
            await asyncio.sleep(delay)
            delay=min(delay*2,1800)

def dashboard(states):
    app=web.Application()
    async def index(req):
        return web.Response(text=(ROOT/"index.html").read_text(encoding="utf-8"),content_type="text/html")
    async def data(req):
        source=req.query.get("service",next(iter(states)))
        if source not in states:
            raise web.HTTPNotFound()
        s=states[source]
        export=req.path=="/history.csv"
        cutoff=int(time.time())-(30 if export else 1)*86400
        rows=[dict(x) for x in s["db"].execute("SELECT * FROM samples WHERE t>=? ORDER BY t",(cutoff,))] if s.get("db") else []
        if export:
            buf=io.StringIO()
            w=csv.writer(buf)
            w.writerow(["local_time","mode",*FIELDS])
            for row in rows:
                w.writerow([datetime.fromtimestamp(row["t"]).astimezone().isoformat(),row["mode"],*(row[k] for k in FIELDS)])
            return web.Response(text=buf.getvalue(),content_type="text/csv",headers={"Content-Disposition":"attachment; filename=ecodan.csv"})
        return web.json_response(dict(services=list(states),source=source,status=s["status"],rows=rows),headers={"Cache-Control":"no-store"})
    app.router.add_get("/",index)
    app.router.add_get("/data",data)
    app.router.add_get("/history.csv",data)
    return app

async def main():
    warnings.simplefilter("error", getpass.GetPassWarning)
    choice=input("1 Demo | 2 MELCloud | 3 MELCloud Home | 4 Both : ").strip()
    while choice not in ("1","2","3","4"):
        choice=input("Choose 1, 2, 3 or 4: ").strip()
    services={"1":["Demo"],"2":["Classic"],"3":["Home"],"4":["Classic","Home"]}[choice]
    hosts=["127.0.0.1"]
    if input("Share read-only data on trusted private LAN? [y/N] ").lower()=="y":
        nets=[ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
        available={info[4][0] for info in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET)}
        choices=sorted(addr for addr in available if any(ipaddress.ip_address(addr) in net for net in nets))
        if choices:
            print("Available:", *choices)
            addr=input("Enter PC's private Wi-Fi/Ethernet IPv4 address: ").strip()
            if addr in choices:
                hosts.append(addr)
        if len(hosts)==1:
            print("No matching interface. Using PC only.")
    states={s:{"status":"Connecting"} for s in services}
    accounts={s:None if s=="Demo" else (input(s+" email: ").strip(),getpass.getpass(s+" password: ")) for s in services}
    if any(pair and not all(pair) for pair in accounts.values()):
        print("Email and password required.")
        sys.exit(1)
    runner=web.AppRunner(dashboard(states),access_log=None)
    await runner.setup()
    try:
        for host in hosts:
            try:
                await web.TCPSite(runner,host,8787).start()
                print(f"Open http://{host}:8787")
            except OSError:
                if host=="127.0.0.1":
                    sys.exit("Cannot start on port 8787. Check for an existing monitor.")
                print("LAN unavailable. Using PC only.")
        await asyncio.gather(*(monitor(states[s],s,accounts[s]) for s in services),asyncio.Event().wait())
    finally:
        await runner.cleanup()

if __name__=="__main__":
    try:
        asyncio.run(main())
    except (getpass.GetPassWarning,EOFError):
        sys.exit("Run Start.cmd from an interactive Windows console for hidden password entry.")
    except KeyboardInterrupt:
        pass
