"""One-time, same-user transition from separate Windows readers to the portal."""
import ipaddress
import json
from pathlib import Path
import sys
import socket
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


def process_image(proc):
    image = Path(proc.exe())
    if image.is_absolute():
        return image.resolve()
    # Some Windows environments report a path with the drive missing.
    # Ask Windows for the full path rather than guessing the drive.
    import ctypes
    from ctypes import wintypes
    import win32api
    query = ctypes.WinDLL("kernel32", use_last_error=True).QueryFullProcessImageNameW
    query.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    query.restype = wintypes.BOOL
    handle = win32api.OpenProcess(0x1000, False, proc.pid)  # QUERY_LIMITED_INFORMATION
    try:
        size = wintypes.DWORD(32768)
        buf = ctypes.create_unicode_buffer(size.value)
        if not query(int(handle), 0, buf, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return Path(buf.value).resolve()
    finally:
        handle.Close()


def mismatch(proc, script, args=()):
    if proc.username().casefold() != psutil.Process().username().casefold():
        return "Windows account"
    if process_image(proc) not in PYTHONS:
        return "Python executable"
    cwd = Path(proc.cwd()).resolve()
    cmd = proc.cmdline()
    if not cmd:
        return "missing command line"
    launcher = Path(cmd[0])
    if launcher.name.lower() not in ("python", "pythonw", "python.exe", "pythonw.exe"):
        return "launcher name"
    if launcher.parent != Path(".") and (cwd / launcher).resolve() not in PYTHONS:
        return "launcher path"
    tail = cmd[1:]
    while tail and tail[0] in ("-u", "-B", "-E", "-s"):
        tail = tail[1:]
    if not tail or tail[0].startswith("-"):
        return "missing script or unsupported interpreter options"
    if (cwd / tail[0]).resolve() != ROOT / script:
        return "project script path"
    if tuple(tail[1:]) != args:
        return "unexpected script arguments"
    return None


def matches(proc, script, args=()):
    return mismatch(proc, script, args) is None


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
    lan = background.lan_address()
    for c in psutil.net_connections(kind="tcp"):
        if c.status != psutil.CONN_LISTEN or c.laddr.port not in (18793, *READERS):
            continue
        host, port = c.laddr
        if isinstance(host, bytes):
            host = host.decode("ascii")
        address = ipaddress.ip_address(host)
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            host = str(address.ipv4_mapped)
        # Reader servers bind only to IPv4 loopback. Another interface may
        # independently use the same port. Never select its owner by port.
        if port in READERS and host != LOCAL:
            continue
        if port == 18793 and host not in (LOCAL, lan):
            if host == "0.0.0.0":
                raise Blocked("Wildcard listener on port 18793. Cannot safely bind the portal.")
            continue
        if not c.pid:
            raise Blocked("Cannot identify a port owner.")
        p = psutil.Process(c.pid)
        if port in READERS:
            candidates = [(READERS[port][0], ())]
        elif host == LOCAL:
            candidates = [("tracker.py", ()), ("tracker.py", ("--bridge",))]
        else:
            candidates = [("lan_view.py", (host,)), ("tracker.py", ())]
        if (host, port) in result and result[host, port] != p:
            raise Blocked(f"Duplicate listener on port {port}.")
        try:
            checks = [mismatch(p, script, args) for script, args in candidates]
        except (psutil.Error, OSError) as exc:
            raise Blocked(f"Cannot inspect port {port}, PID {p.pid} ({type(exc).__name__}).") from exc
        if None not in checks:
            reason = ", ".join(sorted(set(checks)))
            raise Blocked(f"Port {port}, PID {p.pid} failed verification: {reason}.")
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


def check_inventory(running):
    # Fail before any stop if loopback is reachable but its owner is missing.
    for port in (18793, *READERS):
        if (LOCAL, port) in running:
            continue
        try:
            with socket.create_connection((LOCAL, port), timeout=1):
                raise Blocked(f"Listener on {LOCAL}:{port} missing from verified process list.")
        except (ConnectionRefusedError, TimeoutError):
            pass


def upgrade():
    running = listeners()
    check_inventory(running)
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
                check_inventory(online)
                print("Verified the dashboard and both reader routes at http://127.0.0.1:18793/")
                return
        except (OSError, ValueError):
            continue
    raise Blocked("Portal verification timed out. Check private-data/background.log.")


def report(message):
    # Keep only fixed diagnostic labels, never process arguments or credentials.
    try:
        (background.DATA / "portal-upgrade.log").write_text(message + "\n", encoding="utf8")
    except OSError:
        pass
    print(message, flush=True)


if __name__ == "__main__":
    try:
        upgrade()
    except Blocked as exc:
        report(str(exc))
        sys.exit(1)
    except Exception as exc:
        report("Upgrade failed (" + type(exc).__name__ + ").")
        sys.exit(1)
    else:
        report("Portal upgrade verified.")
