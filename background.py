"""Run once from Task Scheduler or every 30 minutes from Windows Startup."""
import argparse
from datetime import datetime
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import subprocess
import time
from urllib.request import build_opener, ProxyHandler

from lan_view import PRIVATE
from weather import _LocalOnly

ROOT=Path(__file__).resolve().parent
DATA=ROOT/"private-data"
PYTHON=ROOT/".venv"/"Scripts"/"pythonw.exe"
LOCAL="127.0.0.1"
INTERVAL=1800
LOG=logging.getLogger("aircon")
OPENER=build_opener(ProxyHandler({}),_LocalOnly())


def launch(script,*args):
    env=os.environ.copy()
    env.pop("ECODAN_LAN",None)  # The restricted LAN view owns the interface.
    subprocess.Popen([str(PYTHON),str(ROOT/script),*args],cwd=ROOT,env=env,
        stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)


def lan_address():
    configured=os.getenv("ECODAN_LAN")
    addresses=socket.gethostbyname_ex(socket.gethostname())[2]
    choices=[a for a in addresses if any(ipaddress.ip_address(a) in n for n in PRIVATE)]
    if configured:
        return configured if configured in choices else None
    return choices[0] if len(choices)==1 else None


def probe(host,port):
    path=f"/data?service=Home&analysis=1&from={int(time.time())-600}" if port==18793 else "/status"
    with OPENER.open(f"http://{host}:{port}{path}",timeout=6) as response:
        return json.load(response)


def health(port,data,now):
    if port==18793:
        if data.get("source")!="Home" or not data.get("active"):
            return "Home login required"
        rows=data.get("rows",[])
        if not rows or not 0<=now-rows[-1]["t"]<=240 or data.get("status")!="Cloud read OK":
            return "Home feed delayed"
        return "healthy"
    if port==18794:
        if not data.get("signed_in"):
            return "Xiaomi sign-in required"
        if not data.get("paired"):
            return "select sensors"
        stamps=data.get("readings",{})
        if any(not 0<=now-(stamps.get(p+" "+f) or 0)<=1800
               for p in ("ceiling","floor") for f in ("temperature","humidity")):
            return "sensor readings delayed"
        return "healthy"
    if not data.get("linked"):
        return "Smart Life sign-in required"
    if data.get("selected") is None:
        return "waiting for thermostat"
    if not 0<=now-(data.get("last") or 0)<=300:
        return "thermostat poll delayed"
    return "thermostat offline" if "offline" in data.get("message","").lower() else "healthy"


def ensure(host,port,script,*args):
    try:
        data=probe(host,port)
    except OSError as exc:
        # Never kill an unknown process or drop an in-memory QR session.
        reason=getattr(exc,"reason",exc)
        if not isinstance(reason,ConnectionRefusedError):
            return "unresponsive or port occupied",{}
        launch(script,*args)
        LOG.info("Started %s on %s:%d",script,host,port)
        for _ in range(12):
            time.sleep(1)
            try:
                data=probe(host,port)
                break
            except OSError:
                continue
        else:
            return "failed to start",{}
    if host!=LOCAL and data.get("local") is not False:
        return "unexpected LAN response",{}
    return health(port,data,int(time.time())),data


def archive_health(data):
    """Keep the original authenticated tracker current while it runs."""
    import event_worker, weather, asyncio
    from history import History
    from contextlib import closing
    h=History()
    with closing(h.db):
        src=weather.match_source(h,data)
        if "analysis" not in data:
            asyncio.run(weather.refresh(h,src))
        latest=dict(h.db.execute("SELECT metric,max(t) FROM reports WHERE src=? AND metric LIKE 'weather_%' GROUP BY metric",(src,)))
        start=int(time.time())//3600*3600
        current=all(latest.get(name,0)>=start for name,*_ in weather.FIELDS.values())
    if "analysis" not in data:
        event_worker.refresh()
    return "current" if current else "delayed"


def check():
    results={}
    for name,port,script in (("dashboard",18793,"tracker.py"),("xiaomi",18794,"xiaomi_gateway.py"),
                             ("smartlife",18797,"smartlife.py"),("lan",18793,"lan_view.py")):
        try:
            host=lan_address() if name=="lan" else LOCAL
            if not host:
                results[name]="no unique private LAN address"
                continue
            status,data=ensure(host,port,script,*([host] if name=="lan" else []))
            results[name]=status
            if name=="lan":
                results["url"]=f"http://{host}:18793/"
            if name=="dashboard" and status=="healthy":
                try:
                    results["weather"]=archive_health(data)
                except Exception as exc:
                    results["archive_error"]=type(exc).__name__
        except Exception as exc:
            results[name+"_error"]=type(exc).__name__
    try:
        import db_maintenance
        results["storage"]=db_maintenance.maintain()
    except Exception as exc:
        results["storage"]={"status":"degraded","error":type(exc).__name__}
    results["checked"]=datetime.now().astimezone().isoformat(timespec="seconds")
    LOG.info("%s",json.dumps(results))
    tmp=DATA/f"health-{os.getpid()}.tmp"
    tmp.write_text(json.dumps(results,indent=2),"utf8")
    tmp.replace(DATA/"health.json")
    return results


def main():
    import msvcrt
    parser=argparse.ArgumentParser()
    parser.add_argument("--watch",action="store_true")
    args=parser.parse_args()
    DATA.mkdir(exist_ok=True)
    LOG.setLevel(logging.INFO)
    LOG.addHandler(RotatingFileHandler(DATA/"background.log",maxBytes=512000,backupCount=3))
    with (DATA/"background.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            return
        while True:
            start=time.time()
            try:
                check()
            except Exception as exc:
                LOG.error("Check failed: %s",type(exc).__name__)
            if not args.watch:
                break
            # Align to the clock so the legacy weather refresh runs on each hour.
            due=(int(start)//INTERVAL+1)*INTERVAL
            while 0 < (remaining:=due-time.time()) <= INTERVAL:
                time.sleep(min(remaining,30))


if __name__=="__main__":
    main()
