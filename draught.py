"""One supervised, time-limited permission to pause the selected fan coil."""
from contextlib import closing, contextmanager
import hashlib
import json
from warmup import forecast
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
    writable, = [f for f in spec["functions"] if f["code"] == "temp_set"]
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
    kind, meta = _metadata(schema,"temp_set")
    wkind, write = _metadata({"temp_set":writable},"temp_set")
    if (kind not in ("integer","value") or wkind not in ("integer","value")
            or any(meta.get(k) != write.get(k) for k in ("scale","unit","step","min","max"))):
        raise ValueError()
    values = decode(status,schema)
    if "beca_target" not in values or "beca_power" not in values:
        raise ValueError()
    return (key,item["product_id"],item["category"],item.get("model"),
            meta["scale"],meta["min"],meta["max"],meta.get("step",1)), values


def settings(values):
    mode = next((k for k in ("hot","heat","heating") if values.get("beca_mode_"+k)), None)
    fan = next((k for k in ("low","mid","medium","high") if values.get("beca_fan_"+k)), None)
    if not (mode and fan and values.get("beca_online",1) == 1 and values.get("beca_power") == 1
            and 20 <= values["beca_room"] < values["beca_target"] <= 30):
        raise ValueError()
    return mode, fan, values["beca_target"]


class Guard:
    def __init__(self, key, src):
        self.key, self.src = key, src
        self.device = hashlib.sha256((src+"|"+key).encode()).hexdigest()
        self.plan = None
        self.clock = None
        self.stats = {}
        self.reset("Monitoring only.")
        with closing_history() as h, h.db:
            h.db.execute("""CREATE TABLE IF NOT EXISTS beca_pauses
                (device TEXT PRIMARY KEY, payload TEXT)""")
            h.db.execute("""CREATE TABLE IF NOT EXISTS beca_actions
                (t INTEGER, device TEXT, reason TEXT, outcome TEXT)""")
            row = h.db.execute("SELECT payload FROM beca_pauses WHERE device=?", (self.device,)).fetchone()
            if row:
                self.plan = json.loads(row[0])
                self.message = "Checking saved target recovery."

    def reset(self, message):
        self.nonce = secrets.token_urlsafe(24)
        self.message = message
        self.tested = self.armed = self.expires = self.deadline = None

    def status(self):
        plan = self.plan
        return dict(nonce=self.nonce, message=self.message, tested=bool(self.tested),
                    until=self.expires, warmup=self.stats, policy="target",
                    restore_at=plan["due"] if plan else None)

    def verify(self, api):
        if active_check() != self.src:
            raise ValueError()
        identity, values = inspect(api, self.key)
        return identity, settings(values)

    def action(self, api, op):
        if self.plan:
            if op == "disarm":
                self.recover(api, force=True)
            return
        previous = self.tested
        self.reset("Disabled. Check Home, device identity, writable target, heating, fixed fan and temperatures.")
        if op == "disarm":
            self.message = "Disabled."
            return
        started = time.monotonic()
        verified = self.verify(api)
        if time.monotonic()-started > 20:
            return
        if op == "test-pause":
            self.pause(api, verified, "test")
        elif op == "arm" and previous and previous == verified:
            with closing_history() as h:
                self.stats = forecast(h,self.src,int(time.time()))
            self.tested = verified
            self.armed = int(time.time())
            self.expires = self.armed + 8*3600
            self.deadline = time.monotonic() + 8*3600
            self.message = "Armed once. Waiting for new paired readings."

    def tick(self, api, values):
        if self.plan:
            self.recover(api)
            return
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
        self.pause(api, verified, "automatic")

    def commit(self, plan, outcome):
        with closing_history() as h, h.db:
            if plan:
                h.db.execute("INSERT INTO beca_pauses VALUES(?,?)",(self.device,json.dumps(plan)))
            else:
                h.db.execute("DELETE FROM beca_pauses WHERE device=?", (self.device,))
            h.db.execute("INSERT INTO beca_actions VALUES(?,?,?,?)",
                         (int(time.time()), self.device, (plan or self.plan)["reason"], outcome))
        self.plan = plan

    def cancel(self, message):
        if self.plan:
            self.commit(None,message)
        self.reset(message)

    def send(self, api, identity, target):
        raw = encode_target(identity,target)
        reply = api.post(f"/v1.1/m/thing/{self.key}/commands", None,
                         {"commands":[{"code":"temp_set","value":raw}]})
        if reply.get("success") is not True or reply.get("result") is not True:
            raise ValueError()
        time.sleep(2)
        actual, v = inspect(api,self.key)
        return actual == identity and v["beca_power"] == 1 and v["beca_target"] == target

    def pause(self, api, verified, reason):
        expiry, deadline = self.expires, self.deadline
        self.test_identity = None
        self.reset("No pause. Check the target range or current settings.")
        identity, (mode, fan, original) = verified
        current, values = inspect(api,self.key)
        if current != identity or settings(values) != verified[1]:
            return
        temporary = max(19, int(values["beca_room"])-2)
        encode_target(identity,temporary)
        encode_target(identity,original)
        now = int(time.time())
        duration = 120 if reason == "test" else 1500
        plan = dict(reason=reason, start=now, due=now+duration, mode=mode, fan=fan,
                    original=original, temporary=temporary,
                    identity=hashlib.sha256(repr(identity).encode()).hexdigest())
        self.clock = time.monotonic()+duration
        self.commit(plan,"target requested")
        if expiry and (int(time.time()) >= expiry or time.monotonic() >= deadline):
            self.cancel("Permission expired before sending.")
            return
        self.message = "Pause unconfirmed. Checking for a temporary target."
        if self.send(api,identity,temporary):
            self.message = f"Temporary target {temporary} C. Previous target {original:g} C."
            if reason == "test":
                self.test_identity = verified

    def recover(self, api, force=False):
        plan = self.plan
        now = int(time.time())
        if now-plan["start"] > 8*3600:
            self.cancel("Recovery too old. Check the target manually.")
            return
        due = (force or now >= plan["due"] or now < plan["start"]
               or (self.clock is not None and time.monotonic() >= self.clock))
        why = "requested" if force else "timer"
        if not due and plan["reason"] == "automatic":
            try:
                with closing_history() as h:
                    self.stats = forecast(h,self.src,now)
                why = self.stats.get("ready")
            except Exception:
                # A forecast failure must not mask a manual override.
                why = None
        identity, v = inspect(api,self.key)
        if (hashlib.sha256(repr(identity).encode()).hexdigest() != plan["identity"]
                or v["beca_power"] != 1 or v["beca_target"] != plan["temporary"]
                or not v.get("beca_mode_"+plan["mode"]) or not v.get("beca_fan_"+plan["fan"])):
            self.cancel("Recovery cancelled. Power, device or settings changed. Check the target.")
            return
        if not why and v.get("beca_room",0) > plan["temporary"]+.5:
            return
        self.message = "Restoration unconfirmed. Checking the device again."
        if self.send(api,identity,plan["original"]):
            self.cancel("Target restored after "+(why or "room cooling")+".")
            if plan["reason"] == "test" and not force and getattr(self,"test_identity",None):
                self.tested = self.test_identity
                self.test_identity = None
                self.message = "Test target restored. Verify the fan stopped and resumed before arming."


def encode_target(identity, target):
    scale, low, high, step = identity[-4:]
    raw = round(target*10**scale)
    if not (19 <= target <= 30 and low <= raw <= high and (raw-low)%step == 0
            and raw/10**scale == target):
        raise ValueError()
    return raw


@contextmanager
def closing_history():
    h = History()
    with closing(h.db):
        yield h
