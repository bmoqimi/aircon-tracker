"""Decode only measurement values. No network, session or device identifiers."""
import json
import re
import sys


def decode(value, field):
    for _ in range(5):
        if isinstance(value, list) and len(value)==1:
            value=value[0]
        elif isinstance(value,dict):
            keys=[key for key in ("value","edata",field) if key in value]
            if len(keys)!=1:
                return None
            value=value[keys[0]]
        elif isinstance(value,str):
            value=value.strip()
            if re.fullmatch(r"[0-9a-fA-F]{4}",value):
                return int.from_bytes(bytes.fromhex(value),"little",signed=field=="temperature")/10
            if re.fullmatch(r"-?\d+(?:\.\d+)?",value):
                return float(value)
            if not value.startswith(('"','[','{')):
                return None
            try:
                value=json.loads(value)
            except ValueError:
                return None
        else:
            return value if type(value) in (float,int) else None
    return None


if __name__=="__main__":
    field,values=json.load(sys.stdin)
    json.dump([decode(v,field) for v in values],sys.stdout,allow_nan=False)
