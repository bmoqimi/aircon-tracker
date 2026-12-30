"""One-time, same-user transition from separate Windows readers to the portal."""
import ipaddress
import json
from pathlib import Path
import sys
import time
from urllib.error import HTTPError

import psutil

import background
import db_maintenance
from reader_session import SessionFile
import vault

ROOT = Path(__file__).resolve().parent
LOCAL = "127.0.0.1"
PYTHONS = {folder / exe for folder in (Path(sys.base_prefix), ROOT / ".venv" / "Scripts")
           for exe in ("python.exe", "pythonw.exe")}
READERS = {18794: ("xiaomi_gateway.py", "xiaomi", "signed_in"),
           18797: ("smartlife.py", "smartlife", "linked")}


class Blocked(Exception):
    pass


def matches(proc, script, args=()):
    if proc.username() != psutil.Process().username() or Path(proc.cwd()).resolve() != ROOT:
        return False
    cmd = proc.cmdline()
    if not cmd or Path(proc.exe()).resolve() not in PYTHONS or (ROOT / cmd[0]).resolve() not in PYTHONS:
        return False
    tail = cmd[2:] if cmd[1:2] == ["-u"] else cmd[1:]
    return bool(tail and (ROOT / tail[0]).resolve() == ROOT / script and tuple(tail[1:]) == args)


def watcher():
    candidates = {}
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() not in ("python.exe", "pythonw.exe"):
            continue
        try:
            if matches(p, "background.py", ("--watch",)):
                candidates[p.pid] = p
        except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
            continue
    # Windows venv redirectors wait for the real interpreter to exit.
    leaves = candidates.keys() - {p.ppid() for p in candidates.values()}
    if len(leaves) > 1:
        raise Blocked("Multiple project watchdogs found.")
    return candidates[leaves.pop()] if leaves else None


def listeners():
    result = {}
    for c in psutil.net_connections(kind="tcp"):
        if c.status != psutil.CONN_LISTEN or c.laddr.port not in (18793, *READERS):
            continue
        host, port = c.laddr
        if not c.pid:
            raise Blocked("Cannot identify a port owner.")
        p = psutil.Process(c.pid)
        if host == LOCAL and port in READERS:
            ok = matches(p, READERS[port][0])
        elif host == LOCAL:
            ok = matches(p, "tracker.py") or matches(p, "tracker.py", ("--bridge",))
        else:
            ok = (port == 18793 and any(ipaddress.ip_address(host) in n for n in background.PRIVATE)
                  and (matches(p, "lan_view.py", (host,)) or matches(p, "tracker.py")))
        if not ok or (host, port) in result:
            raise Blocked(f"Unverified owner of port {port}. No other application will be stopped.")
        result[host, port] = p
    for (host, port), p in result.items():
        if host != LOCAL and p != result.get((LOCAL, 18793)) and not matches(p, "lan_view.py", (host,)):
            raise Blocked("Unknown LAN listener.")
    return result


def read(port, path):
    with background.OPENER.open(f"http://{LOCAL}:{port}{path}", timeout=5) as response:
        return json.load(response)


def dashboard():
    return read(18793, f"/data?service=Home&from={int(time.time()) - 180}")


def unified():
    try:
        return all(key in read(18793, f"/{name}/status") for _, name, key in READERS.values())
    except HTTPError as exc:
        if exc.code != 404:
            raise
        return False


def guard_reader(port):
    _, name, key = READERS[port]
    state = read(port, "/status")
    if state.get("qr") or (state.get("busy") and not state.get("paired")) or type(state.get(key)) is not bool:
        raise Blocked(f"Finish {name} setup first.")
    if state[key] and (state.get("storage") not in ("Saved for this Windows user.",
            "Restored for this Windows user.") or not SessionFile(name).path.is_file()):
        raise Blocked(f"{name} has a session that may be lost. Save the connection first.")


def stop(p):
    p.terminate()
    p.wait(timeout=10)


def upgrade():
    running = listeners()
    watch = watcher()
    current = (LOCAL, 18793) in running and unified()
    if db_maintenance.maintain()["status"] != "ok":
        raise Blocked("Database verification or backup failed.")
    if (LOCAL, 18793) in running and not current:
        data = dashboard()
        for service in {"Home", "Classic"}.intersection(data["services"]) | {"Home"}:
            if not all(vault.load(service) or (False,)):
                raise Blocked(f"Save the {service} login in Windows before restarting.")
    for port in READERS:
        if (LOCAL, port) in running:
            guard_reader(port)
    if listeners() != running:
        raise Blocked("Running services changed. Retry once they settle.")
    if watch and (not current or any(port in READERS for host, port in running)):
        stop(watch)
        watch = None
    tracker = running.get((LOCAL, 18793))
    for p in set(running.values()) - {tracker}:
        stop(p)
    if tracker and not current:
        stop(tracker)
    if not watch:
        background.launch("background.py", "--watch")
    for _ in range(60):
        time.sleep(1)
        try:
            online = listeners()
            owner = online.get((LOCAL, 18793))
            if (owner and set(online.values()) == {owner} and "services" in dashboard()
                    and unified() and watcher()):
                print("Verified the dashboard and both reader routes at http://127.0.0.1:18793/")
                return
        except (OSError, ValueError):
            continue
    raise Blocked("Portal verification timed out. Check private-data/background.log.")


if __name__ == "__main__":
    try:
        upgrade()
    except Blocked as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit("Upgrade failed (" + type(exc).__name__ + "). Check the local installation.")
