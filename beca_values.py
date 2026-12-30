"""Decode read-only Smart Life thermostat status using its product schema."""
import json
import re


def _metadata(schema, code):
    item = schema.get(code)
    if not isinstance(item, dict):
        return "", {}
    kind, values = item.get("type"), item.get("values", {})
    if isinstance(values, str):
        try:
            values = json.loads(values)
        except (ValueError, RecursionError):
            return "", {}
    if not isinstance(kind, str) or not isinstance(values, dict):
        return "", {}
    return kind.lower(), values


def _temperature(raw, spec):
    unit = spec.get("unit")
    if not isinstance(unit, str) or unit.strip().upper() not in ("C", "°C", "℃"):
        return None
    scale, low, high = (spec.get(k) for k in ("scale", "min", "max"))
    if not all(type(v) is int for v in (raw, scale, low, high)):
        return None
    if scale not in (0, 1, 2) or not low <= raw <= high:
        return None
    step = spec.get("step", 1)
    if type(step) is not int or step <= 0 or (raw - low) % step:
        return None
    divisor = 10 ** scale
    if -40 * divisor <= raw <= 85 * divisor:
        return raw / divisor
    return None


def _enum(raw, spec):
    options = spec.get("range")
    if not isinstance(options, list) or not isinstance(raw, str) or raw not in options:
        return None
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}", raw):
        return None
    slug = raw.lower().replace("-", "_")
    # Do not silently combine distinct device settings under the same name.
    if sum(isinstance(v, str) and v.lower().replace("-", "_") == slug for v in options) != 1:
        return None
    return slug


def decode(status, schema):
    """Return only verified fields. The caller must independently verify online status."""
    if not isinstance(status, dict) or not isinstance(schema, dict):
        return {}
    result = {}
    kind, _ = _metadata(schema, "switch")
    if kind in ("bool", "boolean") and type(status.get("switch")) is bool:
        result["beca_power"] = int(status["switch"])
    for code, metric in (("temp_current", "beca_room"), ("temp_set", "beca_target")):
        kind, spec = _metadata(schema, code)
        if kind in ("integer", "value"):
            value = _temperature(status.get(code), spec)
            if value is not None:
                result[metric] = value
    for prefix, codes in (("beca_mode_", ("mode",)),
                          ("beca_fan_", ("fan_speed_enum", "windspeed", "fan_speed"))):
        choices = set()
        for code in codes:
            kind, spec = _metadata(schema, code)
            if kind == "enum":
                slug = _enum(status.get(code), spec)
                if slug is not None:
                    choices.add(slug)
        if len(choices) == 1:
            result[prefix + choices.pop()] = 1
    return result
