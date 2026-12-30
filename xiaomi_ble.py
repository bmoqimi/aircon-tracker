"""Optional read-only Bluetooth SIG Environmental Sensing observer for Windows."""
import argparse
import bedroom
import asyncio
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from urllib.request import build_opener, ProxyHandler

from history import History, ROOT
from weather import match_source, _LocalOnly

POSITIONS = ("ceiling","floor")
MODELS = {"LYWSD03MMC","MJWSD05MMC","LYWSD02MMC"}
ADDRESS = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")
INFO = "0000180a-0000-1000-8000-00805f9b34fb"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
ENVIRONMENT = "0000181a-0000-1000-8000-00805f9b34fb"
TEMPERATURE = "00002a6e-0000-1000-8000-00805f9b34fb"
HUMIDITY = "00002a6f-0000-1000-8000-00805f9b34fb"


class Unsupported(Exception):
    """Stop trying a sensor that cannot provide unambiguous standard readings."""


@dataclass(frozen=True)
class Sensor:
    position: str
    model: str
    address: str = field(repr=False)


def configure(config):
    if not isinstance(config,dict) or not config or set(config)-set(POSITIONS):
        raise ValueError("Choose ceiling, floor or both.")
    result=[]
    addresses=set()
    for pos,spec in config.items():
        if not isinstance(spec,dict) or set(spec)!={"address","model"}:
            raise ValueError("Supply only address and model for each sensor.")
        address=str(spec["address"]).upper().replace("-",":")
        model=str(spec["model"]).upper()
        if model not in MODELS or not ADDRESS.fullmatch(address):
            raise ValueError("Unverified model or invalid Bluetooth address.")
        if address in addresses or address in ("00:00:00:00:00:00","FF:FF:FF:FF:FF:FF"):
            raise ValueError("Each position requires a distinct sensor.")
        addresses.add(address)
        result.append(Sensor(pos,model,address))
    return result


def characteristic(client, service_uuid, char_uuid):
    services=[s for s in client.services if s.uuid.lower()==service_uuid]
    if len(services)!=1:
        raise Unsupported()
    matches=[c for c in services[0].characteristics if c.uuid.lower()==char_uuid]
    if len(matches)!=1 or "read" not in matches[0].properties:
        raise Unsupported()
    return matches[0]


def decode(raw, *, temperature):
    if not isinstance(raw,(bytes,bytearray)) or len(raw)!=2:
        raise Unsupported()
    # Bluetooth SIG temperature is signed, humidity unsigned. Both are hundredths.
    value=int.from_bytes(raw,"little",signed=temperature)
    if not 0<=value<=(6000 if temperature else 9900):
        raise ValueError("Reading outside model range.")
    return value/100


async def read(sensor, factory):
    """Check the selected device and its standard model before reading values."""
    async with asyncio.timeout(30):
        async with factory(sensor.address, pair=False, services=[INFO,ENVIRONMENT],
                           timeout=12,winrt={"use_cached_services":False}) as client:
            if client.address.upper().replace("-",":")!=sensor.address:
                raise Unsupported()
            model=characteristic(client,INFO,MODEL)
            data=await client.read_gatt_char(model,use_cached=False)
            if bytes(data).rstrip(b"\x00")!=sensor.model.encode("ascii"):
                raise Unsupported()
            temp=characteristic(client,ENVIRONMENT,TEMPERATURE)
            rh=characteristic(client,ENVIRONMENT,HUMIDITY)
            c=decode(await client.read_gatt_char(temp,use_cached=False),temperature=True)
            pct=decode(await client.read_gatt_char(rh,use_cached=False),temperature=False)
            return c,pct,datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def home_data():
    now=int(time.time())
    url=f"http://127.0.0.1:18793/data?service=Home&from={now-600}"
    with build_opener(ProxyHandler({}),_LocalOnly()).open(url,timeout=5) as res:
        data=json.loads(res.read(2_000_000))
    if not data.get("rows") or not 0<=now-data["rows"][-1]["t"]<=180:
        raise ValueError("Home feed stale.")
    return data


async def collect(history,sensors,factory,*,watch=False,interval=300):
    """Observe sequentially. An unsupported profile is never automatically retried."""
    source=None
    pending={s.position:s for s in sensors}
    delays={pos:0 for pos in pending}
    due={pos:0 for pos in pending}
    while pending:
        try:
            active=match_source(history,await asyncio.to_thread(home_data))
        except Exception:
            print("No unique fresh Home feed. No sensor samples saved.",flush=True)
            if not watch:
                return 2
            await asyncio.sleep(interval)
            continue
        if source is not None and source!=active:
            print("Home source changed. Stopping observation.")
            return 2
        source=active
        failed=False
        for pos,sensor in list(pending.items()):
            if time.monotonic()<due[pos]:
                continue
            try:
                temperature,humidity,stamp=await read(sensor,factory)
            except Unsupported:
                print(f"{pos}: model or standard read profile unavailable. Use the gateway.",flush=True)
                del pending[pos]
                failed=True
                continue
            except Exception:
                print(f"{pos}: no valid reading. Check range or use the gateway.",flush=True)
                failed=True
                delays[pos]=min(3600,max(interval,delays[pos]*2))
                due[pos]=time.monotonic()+delays[pos]
                continue
            delays[pos]=0
            due[pos]=time.monotonic()+interval
            bedroom.store(history,source,[dict(placement=pos,time=stamp,
                                              temperature=temperature,humidity=humidity)])
            print(f"{pos}: temperature and humidity saved at {stamp}",flush=True)
        if not watch:
            return int(failed)
        if pending:
            await asyncio.sleep(max(1,min(due[pos] for pos in pending)-time.monotonic()))
    return 1


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once",action="store_true")
    mode.add_argument("--watch",action="store_true")
    parser.add_argument("--interval",type=int,default=300,help="Seconds between readings (minimum 60)")
    args=parser.parse_args()
    if args.interval<60:
        parser.error("Use an interval of at least 60 seconds.")
    if sys.platform!="win32" or sys.getwindowsversion().build<22000:
        print("This optional reader requires Windows 11.")
        return 2
    logging.disable(logging.CRITICAL)
    try:
        from bleak import BleakClient
    except ImportError:
        print("Install requirements-ble.txt first.")
        return 2
    try:
        config=Path(os.environ["LOCALAPPDATA"])/"EcodanMonitor"/"xiaomi-ble.json"
        sensors=configure(json.loads(config.read_text(encoding="utf-8-sig")))
    except (KeyError,OSError,ValueError):
        print("Missing or invalid local BLE configuration. See BLE.md.")
        return 2
    path=ROOT/"tracker.sqlite"
    if not path.is_file():
        print("No tracker archive found.")
        return 2
    try:
        history=History(path)
        with closing(history.db):
            return asyncio.run(collect(history,sensors,BleakClient,watch=args.watch,interval=args.interval))
    except KeyboardInterrupt:
        return 0
    except Exception:
        print("BLE reader stopped. Check local tracker and Bluetooth availability.")
        return 1


if __name__=="__main__":
    raise SystemExit(main())
