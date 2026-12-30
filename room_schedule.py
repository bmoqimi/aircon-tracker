"""Read-only weekly room comparisons in Madrid time. No device commands or defaults."""
from datetime import datetime
import re
from zoneinfo import ZoneInfo

MADRID = ZoneInfo("Europe/Madrid")


def _temperature(value):
    # Match the thermometer archive's validity envelope, not thermostat setpoint limits.
    return type(value) in (int, float) and -40 <= value <= 85


def _target(changes, minute):
    if not isinstance(changes, list):
        raise ValueError("Expected a list of weekly changes")
    slots = {}
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"days", "time", "target"}:
            raise ValueError("Each change needs days, time and target")
        days, clock, target = change["days"], change["time"], change["target"]
        if not isinstance(days, list) or not days or not _temperature(target):
            raise ValueError("Expected weekdays and a numeric Celsius target")
        if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
            raise ValueError("Expected local HH:MM")
        for day in days:
            if type(day) is not int or not 0 <= day <= 6:
                raise ValueError("Weekday must be 0 (Monday) through 6 (Sunday)")
            slot = day * 1440 + int(clock[:2]) * 60 + int(clock[3:])
            if slot in slots:
                raise ValueError("Duplicate weekly change in one room")
            slots[slot] = target
    if not slots:
        return None
    # Before the first change of this week the previous week's final target applies.
    return slots[max((s for s in slots if s <= minute), default=max(slots))]


def evaluate(schedules, readings, *, now, max_age=600):
    """Compare {room: [{days: [0,...], time: '07:30', target: 21}]} with
    {room: {t: Unix seconds, value: Celsius}}. Positive delta means below target.
    Skipped spring changes take effect at 03:00. Autumn changes apply only once.
    """
    if not isinstance(schedules, dict) or not isinstance(readings, dict):
        raise ValueError("Expected room maps")
    if type(now) is not int or now < 0 or type(max_age) is not int or max_age < 0:
        raise ValueError("Expected nonnegative integer seconds")
    local = datetime.fromtimestamp(now, MADRID)
    # At the second 02:xx in autumn, all changes up to 02:59 have already happened.
    minute = local.weekday() * 1440 + local.hour * 60 + (59 if local.fold else local.minute)
    result = {}
    for room in dict.fromkeys([*schedules, *readings]):
        if not isinstance(room, str) or not room.strip() or room.strip() != room:
            raise ValueError("Expected a nonempty room name without outer whitespace")
        target = _target(schedules.get(room, []), minute)
        sample = readings.get(room)
        temperature = None
        if sample is None:
            status = "missing"
        elif (not isinstance(sample, dict) or type(sample.get("t")) is not int
              or not 0 <= sample["t"] <= now or not _temperature(sample.get("value"))):
            status = "invalid"
        elif now - sample["t"] > max_age:
            status = "stale"
        else:
            status, temperature = "ok", sample["value"]
        result[room] = dict(target=target, temperature=temperature,
                            delta=round(target-temperature, 3) if target is not None and status == "ok" else None,
                            status="unscheduled" if target is None else status)
    return result
