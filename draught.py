"""One supervised, time-limited permission to turn off the selected fan coil."""
from contextlib import closing, contextmanager
import hashlib
import secrets
import time

from beca_values import decode, _metadata
from history import History
from xiaomi_gateway import active_check


def candidate(rows, points, now, since):
    """Use physical_positions-normalized observations only. No interpolation."""
    def series(metric):
        return [(p["t"], p["value"]) for p in points
                if p["metric"] == metric and max(since, now-1800) < p["t"] <= now]

    outlet = series("xiaomi_ceiling_temperature")  # heater
    room = series("xiaomi_floor_temperature")      # further
    if len(outlet) < 2 or len(room) < 2:
        return False
    (a, first), (b, last) = outlet[-2:]
    (c, ref), (d, current) = room[-2:]
    if not (300 <= b-a <= 900 and c < d and max(abs(a-c), abs(b-d)) <= 300
            and now-min(b,d) <= 900 and 15 <= last < first < 28
            and 19 <= ref <= 30 and 19 <= current <= 30
            and first-ref < 4 and last-current < 4):
        return False
    start = min(a, c, now-600)
    if start <= since:
        return False
    polls = [r for r in rows if start-105 <= r["t"] <= now]
    if not polls or polls[0]["t"] > start or now-polls[-1]["t"] > 105:
        return False
    return (all(0 < y["t"]-x["t"] <= 105 for x,y in zip(polls,polls[1:]))
            and all(r.get("power") is True and r.get("error") is False
                    and r.get("zone_mode") in ("HeatFlowTemperature","HeatRoomTemperature")
                    and (r.get("mode"),r.get("operation")) in
                    (("Idle","Stop"),("Hot water","HotWater")) for r in polls))


def evidence(h, src, now, since):
    marker = h.db.execute("""SELECT t,value FROM reports WHERE src=? AND
        metric='xiaomi_placement_verified' ORDER BY t DESC LIMIT 1""",(src,)).fetchone()
    if not marker or marker[1] != 1 or marker[0] > now:
        return False
    rows, points, _ = h.read(src, now-2000, now)
    return candidate(rows, points, now, max(marker[0], since))


def inspect(api, key):
    def read(path, params=None):
        data = api.get(path, params)
        if data.get("success") is not True:
            raise ValueError()
        return data["result"]

    spec = read(f"/v1.1/m/life/{key}/specifications")
    switches = [f for f in spec["functions"] if f["code"] == "switch"]
    if len(switches) != 1 or switches[0]["type"].lower() not in ("bool","boolean"):
        raise ValueError()
    item, = read("/v1.0/m/life/ha/devices/detail", {"devIds":key})
    if (item["id"] != key or item["online"] is not True or not item["product_id"]
            or item["category"] not in ("wk","wkf")
            or (item.get("model") and item["model"].upper() != "BAC-3000ALW")):
        raise ValueError()
    schema = {f["code"]:f for f in spec["status"]}
    status = {f["code"]:f["value"] for f in item["status"]}
    if len(schema) != len(spec["status"]) or len(status) != len(item["status"]):
        raise ValueError()
    if any(_metadata(schema,k)[1].get("unit","").strip().upper() not in ("C","\u00b0C","\u2103")
           for k in ("temp_set","temp_current")):
        raise ValueError()
    return (key, item["product_id"], item["category"], item.get("model")), decode(status,schema)


def settings(values):
    mode = next((k for k in ("hot","heat","heating") if values.get("beca_mode_"+k)), None)
    fan = next((k for k in ("low","mid","medium","high") if values.get("beca_fan_"+k)), None)
    if not (mode and fan and values.get("beca_online",1) == 1 and values.get("beca_power") == 1
            and 19 <= values["beca_room"] < values["beca_target"] <= 30):
        raise ValueError()
    return mode, fan, values["beca_target"]


class Guard:
    def __init__(self, key, src):
        self.key, self.src = key, src
        self.reset("Monitoring only. No permission to switch off.")

    def reset(self, message):
        self.nonce = secrets.token_urlsafe(24)
        self.message = message
        self.tested = self.armed = self.expires = self.deadline = None

    def status(self):
        return dict(nonce=self.nonce, message=self.message, tested=bool(self.tested),
                    until=self.expires)

    def verify(self, api):
        if active_check() != self.src:
            raise ValueError()
        identity, values = inspect(api, self.key)
        return identity, settings(values)

    def action(self, api, op):
        previous = self.tested
        self.reset("Disabled. Check Home, device identity, writable switch, heating, fixed fan and temperatures.")
        if op == "disarm":
            self.message = "Disabled."
            return
        started = time.monotonic()
        verified = self.verify(api)
        if time.monotonic()-started > 20:
            return
        if op == "test-off":
            self.off(api, verified, "test")
        elif op == "arm" and previous and previous == verified:
            self.tested = verified
            self.armed = int(time.time())
            self.expires = self.armed + 8*3600
            self.deadline = time.monotonic() + 8*3600
            self.message = "Armed once. Waiting for new paired readings."

    def tick(self, api, values):
        if not self.armed:
            return
        try:
            now = int(time.time())
            if not self.armed <= now < self.expires or time.monotonic() >= self.deadline:
                self.reset("Permission expired.")
                return
            if settings(values) != self.tested[1]:
                raise ValueError()
            with closing_history() as h:
                if not evidence(h,self.src,now,self.armed):
                    return
            started = time.monotonic()
            verified = self.verify(api)
            if verified != self.tested or time.monotonic()-started > 20:
                raise ValueError()
            with closing_history() as h:
                if not evidence(h,self.src,int(time.time()),self.armed):
                    return
            if int(time.time()) >= self.expires or time.monotonic() >= self.deadline:
                raise ValueError()
        except Exception:
            self.reset("Disabled. Thermostat settings changed or checks failed.")
            return
        self.off(api, verified, "automatic")

    def off(self, api, verified, reason):
        expiry = self.expires
        deadline = self.deadline
        self.reset("Off outcome unknown. Check the thermostat directly. No retry.")
        with closing_history() as h:
            with h.db:
                h.db.execute("""CREATE TABLE IF NOT EXISTS beca_actions
                    (t INTEGER, device TEXT, reason TEXT, outcome TEXT)""")
                event = h.db.execute("INSERT INTO beca_actions VALUES(?,?,?,?)",
                    (int(time.time()), hashlib.sha256(self.key.encode()).hexdigest(),
                     reason, "unknown")).lastrowid
            if expiry and (int(time.time()) >= expiry or time.monotonic() >= deadline):
                with h.db:
                    h.db.execute("UPDATE beca_actions SET outcome='expired' WHERE rowid=?", (event,))
                self.message = "Permission expired before sending."
                return
            reply = api.post(f"/v1.1/m/thing/{self.key}/commands", None,
                             {"commands":[{"code":"switch","value":False}]})
            if reply.get("success") is not True or reply.get("result") is not True:
                return
            time.sleep(2)
            identity, values = inspect(api,self.key)
            if identity != verified[0] or values.get("beca_power") != 0:
                return
            with h.db:
                h.db.execute("UPDATE beca_actions SET outcome='reported off' WHERE rowid=?", (event,))
            self.message = "Smart Life reports off. Check airflow. Restart manually when appropriate."
            if reason == "test":
                self.tested = verified



@contextmanager
def closing_history():
    h = History()
    with closing(h.db):
        yield h
