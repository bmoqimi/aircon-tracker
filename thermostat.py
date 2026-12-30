"""Optional single-device observer. No scans, pairing or equipment writes."""
import argparse
from contextlib import closing
import ipaddress
import json
import math
import os
from pathlib import Path
import sqlite3
import time
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler

from history import DAYS, ROOT, epoch
from simulation import HEATING_MODES, RUNNING_FANS, Study, valid_inlet

DB = ROOT / "thermostat.sqlite"
FIELDS = ("power", "thermostat_mode", "room", "target", "fan", "valve", "fan_inhibited")
ENUMS = {"thermostat_mode": {"heating", "cooling", "ventilation", "auto"},
         "fan": RUNNING_FANS | {"off"}}
MODES = HEATING_MODES | {"Cooling", "Legionella", "Freeze protection"}
NETWORKS = tuple(ipaddress.ip_network(n) for n in
                 ("192.168.0.0/16", "172.16.0.0/12", "10.0.0.0/8"))


def external_folder():
    folder = (Path(os.environ["LOCALAPPDATA"]) / "EcodanMonitor").resolve()
    if not folder.is_absolute() or folder.is_relative_to(Path(__file__).resolve().parent):
        raise ValueError("Configuration must be outside the project")
    return folder


def read_json(path):
    if path.is_symlink() or path.stat().st_size > 32768:
        raise ValueError("Invalid input file")
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError("Invalid JSON object")
    return obj


def validate(cfg):
    allowed = {"service", "address", "version", "fields", "pipe", "independent",
               "low", "high", "delay", "restore_delay", "stale", "interval"}
    if set(cfg) - allowed or cfg.get("service", "Home") not in ("Home", "Classic"):
        raise ValueError("Unknown configuration property or service")
    if any(type(cfg.get(k, False)) is not bool for k in ("pipe", "independent")):
        raise ValueError("Use JSON booleans")
    if "address" in cfg:
        ip = ipaddress.IPv4Address(cfg["address"])
        if str(ip) != cfg["address"] or not any(ip in n for n in NETWORKS):
            raise ValueError("Expected a single private IPv4 address")
        if cfg.get("version") not in (3.1, 3.2, 3.3, 3.4, 3.5):
            raise ValueError("Set the device protocol version")
    elif not cfg.get("pipe"):
        raise ValueError("Configure a thermostat or a pipe measurement")
    seen = set()
    for name, spec in cfg.get("fields", {}).items():
        dp = spec.get("dp")
        if (name not in FIELDS or not isinstance(dp, str) or not dp.isdecimal()
                or not 1 <= int(dp) <= 255 or dp in seen):
            raise ValueError("Invalid or duplicate datapoint")
        seen.add(dp)
        if name in ("room", "target"):
            if spec.get("divisor") not in (1, 2, 10, 100):
                raise ValueError("Provide the confirmed temperature divisor")
        elif name in ENUMS or "map" in spec:
            values = spec["map"]
            if not isinstance(values, dict) or not values:
                raise ValueError("Missing mapping")
            for value in values.values():
                if name in ENUMS and value not in ENUMS[name]:
                    raise ValueError("Unknown state")
                if name not in ENUMS and type(value) is not bool:
                    raise ValueError("Expected boolean mapping")
    interval, stale = cfg.get("interval", 60), cfg.get("stale", 105)
    if type(interval) is not int or type(stale) is not int or not 15 <= interval <= stale <= 300:
        raise ValueError("Check polling and stale intervals")
    for k in ("delay", "restore_delay", "low", "high"):
        if k in cfg and (type(cfg[k]) not in (int, float) or not math.isfinite(cfg[k])):
            raise ValueError("Invalid simulation threshold")
    return Study(**{k: cfg[k] for k in ("low","high","delay","restore_delay","stale") if k in cfg})


def read_device(cfg):
    # A specific address and credentials must be provided. Never use auto-discovery.
    validate(cfg)
    if not cfg.get("address"):
        return {}
    import tinytuya
    import vault
    pair = vault.load("Tuya")
    if not pair or not all(pair):
        raise ValueError("No device entry")
    device = tinytuya.Device(pair[0], address=cfg["address"], local_key=pair[1],
                             connection_timeout=4, connection_retry_limit=1,
                             version=cfg["version"], persist=False)
    try:
        result = device.status()
        if not isinstance(result, dict) or not isinstance(result.get("dps"), dict):
            raise ValueError("Status unavailable")
        return {str(k): v for k,v in result["dps"].items()
                if str(k).isdecimal() and len(str(k)) <= 3}
    finally:
        device.close()


def normalize(dps, fields):
    out = dict.fromkeys(FIELDS)
    for name, spec in fields.items():
        raw = dps.get(spec["dp"])
        if raw is None:
            continue
        if name in ("room", "target"):
            if type(raw) in (float, int) and -5000 <= raw <= 7500:
                value = raw / spec["divisor"]
                if -50 <= value <= 75:
                    out[name] = value
        elif "map" in spec:
            key = str(raw).lower() if type(raw) is bool else str(raw)
            out[name] = spec["map"].get(key)
        elif type(raw) is bool:
            out[name] = raw
    return out


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_plant(service):
    client = build_opener(ProxyHandler({}), NoRedirect())
    url = f"http://127.0.0.1:18793/data?service={service}&from={int(time.time())-600}"
    with client.open(url, timeout=4) as response:
        payload = json.load(response)
    if (payload.get("source") != service or not payload.get("active")
            or payload.get("status") != "Cloud read OK" or not payload.get("rows")):
        return {}
    return payload["rows"][-1]


def read_pipe(path):
    obj = read_json(path)
    value = obj.get("celsius")
    return value if valid_inlet(value) else None, epoch(obj.get("observed_at"))


def initialize(db):
    db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS samples(t INTEGER PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS policy(id INTEGER PRIMARY KEY, disabled INTEGER, manual INTEGER,
                                         revision INTEGER);
        INSERT OR IGNORE INTO policy VALUES(1,1,0,0);
        CREATE TABLE IF NOT EXISTS actions(t INTEGER, action TEXT);
    """)


def policy(db):
    disabled, manual, rev = db.execute("SELECT disabled,manual,revision FROM policy WHERE id=1").fetchone()
    return dict(disabled=bool(disabled), override=bool(manual), revision=rev)


CHANGES = {"disable":"disabled=1", "enable":"disabled=0", "override":"manual=1", "resume":"manual=0"}


def change(db, action):
    with db:
        db.execute(f"UPDATE policy SET {CHANGES[action]}, revision=revision+1 WHERE id=1")
        db.execute("INSERT INTO actions VALUES(?,?)", (int(time.time()), action))
    return policy(db)


def fresh(t, observed, stale):
    return type(observed) is int and 0 <= t - observed <= stale


def decide(study, row, controls, independent):
    if study.enabled is not True or controls["disabled"] or controls["override"]:
        return study.abstain("disabled or manual override")
    if row["status"] != "OK":
        return study.abstain(row["status"])
    if row["power"] is not True or row["thermostat_mode"] != "heating":
        return study.abstain("thermostat off, cooling or unverified")
    if row["fan_inhibited"] is True:
        return study.abstain("existing fan inhibit")
    return study.step(row["t"], row["mode"], row["inlet"], row["inlet_time"],
                      fan=row["fan"], heating=True, independent=independent)


def observe(cfg, folder):
    service = cfg.get("service","Home")
    issues = []
    dps = {}
    if "address" in cfg:
        try:
            dps = read_device(cfg)
        except Exception:
            issues.append("thermostat unavailable")
    else:
        issues.append("no thermostat configured")
    values = normalize(dps, cfg.get("fields", {}))
    if any(values[k] is None for k in ("power","thermostat_mode","fan")):
        issues.append("incomplete mapping")
    try:
        plant = read_plant(service)
    except Exception:
        plant = {}
    inlet = observed = None
    if cfg.get("pipe"):
        try:
            inlet, observed = read_pipe(folder/"inlet.json")
        except Exception:
            pass
    t = int(time.time())
    stale = cfg.get("stale",105)
    measured = epoch(plant.get("device_time"))
    mode = plant.get("mode")
    if not fresh(t, plant.get("t"), stale):
        issues.append("cloud poll missing or stale")
    elif not fresh(t, measured, stale):
        issues.append("device time unknown or stale")
    if inlet is None or not fresh(t, observed, stale):
        issues.append("inlet missing or stale")
    if plant.get("frost_active") is True:
        issues.append("frost protection active")
    if plant.get("error") is True or plant.get("power") is False:
        issues.append("heat pump fault or off")
    return dict(values, t=t, mode=mode if mode in MODES else None, service=service,
                inlet=inlet, inlet_time=observed, plant_time=measured,
                status="; ".join(issues) or "OK", stale_after=stale)


def log_sample(db, row, study, independent):
    with db:
        db.execute("BEGIN IMMEDIATE")
        controls = policy(db)
        if controls["revision"] != getattr(study, "_revision", None):
            study.abstain("policy changed")
            study._revision = controls["revision"]
        study.enabled = not controls["disabled"]
        decision, reason = decide(study, row, controls, independent)
        result = dict(row, **controls, decision=decision, reason=reason,
                      simulated_inhibition=study.inhibited, saved_fan=study.original or None)
        db.execute("INSERT OR REPLACE INTO samples VALUES(?,?)",
                   (row["t"],json.dumps(result,allow_nan=False)))
        cutoff = row["t"] - DAYS*86400
        db.execute("DELETE FROM samples WHERE t<?",(cutoff,))
        db.execute("DELETE FROM actions WHERE t<?",(cutoff,))
    return result


def recent(start, end, limit=500):
    if not DB.is_file():
        return []
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        result = db.execute("SELECT payload FROM samples WHERE t BETWEEN ? AND ? ORDER BY t DESC LIMIT ?",
                            (start, end, min(5000,max(1,int(limit)))))
        return [json.loads(r[0]) for r in result][::-1]


def latest():
    rows = recent(0, 2**62, 1)
    if not rows:
        return None
    row = rows[-1]
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=1)) as db:
        controls = policy(db)
    now = int(time.time())
    row["stale"] = any(not fresh(now, row.get(field), row["stale_after"])
                       for field in ("t", "inlet_time", "plant_time"))
    if row["revision"] != controls["revision"] or row["stale"]:
        row.update(controls, decision="ABSTAIN", simulated_inhibition=False, saved_fan=None,
                   reason="worker or input stale" if row["stale"] else "policy changed, waiting for next poll")
    return row


def evidence(rows):
    """Count passive observations only. A demand bit cannot establish mechanical position."""
    previous = None
    totals = {"samples":0, "power_off_valve_on":0, "power_off_valve_off":0,
              "power_off_valve_unknown":0, "fan_off_valve_on":0,
              "inhibit_on_valve_on":0, "power_down_edges":0,
              "valve_signal_fell_at_power_down":0}
    for row in rows:
        totals["samples"] += 1
        valve = row.get("valve")
        if row.get("power") is False:
            name = "on" if valve is True else "off" if valve is False else "unknown"
            totals["power_off_valve_"+name] += 1
            if (previous and previous.get("power") is True
                    and previous.get("service")==row.get("service")
                    and 0 < row["t"]-previous["t"] <= row.get("stale_after",105)):
                totals["power_down_edges"] += 1
                if previous.get("valve") is True and valve is False:
                    totals["valve_signal_fell_at_power_down"] += 1
        if valve is True:
            if row.get("fan")=="off":
                totals["fan_off_valve_on"] += 1
            if row.get("fan_inhibited") is True:
                totals["inhibit_on_valve_on"] += 1
        previous = row
    return totals


def main():
    parser = argparse.ArgumentParser(description="Optional read-only thermostat and pipe observations")
    parser.add_argument("action", choices=["once","watch","inspect","show","evidence",*CHANGES])
    action = parser.parse_args().action
    if action=="evidence":
        print(json.dumps(evidence(recent(0,int(time.time()),5000))))
        return
    if action=="show":
        print(json.dumps(latest()))
        return
    if action in CHANGES:
        DB.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(DB)) as db:
            initialize(db)
            print(json.dumps(change(db,action)))
        return
    folder = external_folder()
    cfg = read_json(folder/"thermostat.json")
    study = validate(cfg)
    if action=="inspect":
        dps = read_device(cfg)
        print(json.dumps({"datapoint_types": {k:type(v).__name__ for k,v in dps.items()},
                          "mapped":normalize(dps,cfg.get("fields",{}))}))
        return
    DB.parent.mkdir(exist_ok=True,parents=True)
    with closing(sqlite3.connect(DB)) as db:
        initialize(db)
        interval = cfg.get("interval",60)
        delay = interval
        while True:
            row = observe(cfg,folder)
            saved = log_sample(db,row,study,cfg.get("independent",False))
            print(json.dumps(saved),flush=True)
            if action=="once":
                return
            delay = min(300,delay*2) if "thermostat unavailable" in row["status"] else interval
            time.sleep(delay)


if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        raise SystemExit(f"{type(exc).__name__}: check local configuration and THERMOSTAT.md") from None
