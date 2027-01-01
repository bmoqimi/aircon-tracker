"""Observed delay from an Ecodan heating start to the first warm outlet sample."""
from bisect import bisect_left
from math import ceil
from statistics import median


def heating(r):
    return (r.get("mode") == "Space heating" and r.get("operation") == "Heating"
            and r.get("power") is True and r.get("error") is False
            and r.get("zone_mode") in ("HeatFlowTemperature","HeatRoomTemperature"))


def estimate(rows, points, now, since):
    outlet = [(p["t"],p["value"]) for p in points
              if p["metric"] == "xiaomi_ceiling_temperature" and since < p["t"] <= now]
    room = [(p["t"],p["value"]) for p in points
            if p["metric"] == "xiaomi_floor_temperature" and since < p["t"] <= now]
    samples = []
    attempts = 0
    start = None
    last = None
    for index,r in enumerate(rows):
        t = r["t"]
        if t <= since or t > now:
            continue
        if not heating(r) or not last or not 0 < t-last["t"] <= 105:
            start = None
        elif start is None and last.get("mode") in ("Idle","Hot water"):
            start = t
            i = bisect_left(outlet,(t,))
            if (i and t-outlet[i-1][0] <= 900 and 15 <= outlet[i-1][1] < 28
                    and t <= now-1500):
                attempts += 1
                for stamp,value in outlet[i:i+4]:
                    if stamp-t > 1500:
                        break
                    period = rows[index:index+32]
                    relevant = [x for x in period if x["t"] <= stamp]
                    if (stamp-relevant[-1]["t"] > 105 or not all(map(heating,relevant))
                            or any(b["t"]-a["t"] > 105 for a,b in zip(relevant,relevant[1:]))):
                        break
                    if 29 <= value <= 50:
                        samples.append(stamp-t)
                        break
        last = r
    samples.sort()
    result = dict(cycles=attempts, warm=len(samples),
                  median=round(median(samples)) if samples else None,
                  delay=None, ready=None)
    if len(samples) >= 8 and len(samples) >= attempts*.8:
        result["delay"] = samples[ceil(.8*len(samples))-1]
    if start is None or now-last["t"] > 105 or not room or not outlet:
        return result
    t, temp = outlet[-1]
    rt, ref = room[-1]
    if min(t,rt) < now-900 or not 15 <= temp <= 50 or not 15 <= ref <= 32:
        return result
    if t >= start and now-start >= 60 and temp >= 29 and temp-ref >= 5:
        result["ready"] = "warm outlet"
    elif (result["delay"] and now-start >= max(120,result["delay"]) and
          (t < start or (temp >= 27 and temp-ref >= 3 and t < start+result["delay"]))):
        result["ready"] = "sustained heating and historical warm-up"
    return result


def forecast(h, src, now):
    marker = h.db.execute("""SELECT t,value FROM reports WHERE src=? AND
        metric='xiaomi_placement_verified' ORDER BY t DESC LIMIT 1""",(src,)).fetchone()
    if not marker or marker[1] != 1 or marker[0] > now:
        return {}
    rows, points, _ = h.read(src,max(now-7*86400,marker[0]),now)
    return estimate(rows,points,now,marker[0])
