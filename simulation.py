"""Offline fan-inhibition study only. No account, network or equipment access."""
from dataclasses import dataclass
import argparse, csv, json, math
from history import epoch

@dataclass
class Study:
    low:float=28
    high:float=32
    delay:int=120
    stale:int=105
    enabled:bool=False
    candidate:str=""
    since:int=0
    last:int=0
    inhibited:bool=False
    original:str=""

    def __post_init__(self):
        if not (0<self.low<self.high<90 and self.delay>=0 and self.stale>0):
            raise ValueError("Check thresholds and timing")

    def step(self,t,mode,inlet,observed,fan=None,override=False,heating=False,independent=False):
        reason=None
        if not self.enabled or override: reason="disabled or manual override"
        elif not heating or mode in ("Cooling","Freeze protection","Legionella","Unknown"): reason="season or protection"
        elif not independent or not fan: reason="independent fan control or setting unverified"
        elif not observed or not 0<=t-observed<=self.stale: reason="missing or stale inlet timestamp"
        elif not isinstance(inlet,(int,float)) or not math.isfinite(inlet) or not -10<inlet<95: reason="missing or invalid inlet"
        elif self.last and not 0<t-self.last<=self.stale: reason="sample gap"
        self.last=t
        if reason:
            self.candidate=""
            self.inhibited=False
            self.original=""
            return "ABSTAIN",reason
        target="hold"
        if inlet<self.low and not self.inhibited: target="inhibit"
        if inlet>self.high and mode=="Space heating" and self.inhibited: target="restore"
        if target!=self.candidate:
            self.candidate=target
            self.since=t
        if target=="hold" or t-self.since<self.delay: return "WAIT","hysteresis or delay"
        self.candidate=""
        self.inhibited=target=="inhibit"
        if self.inhibited:
            self.original=fan
            return "WOULD_INHIBIT","low measured inlet"
        return "WOULD_RESTORE",self.original

if __name__=="__main__":
    parser=argparse.ArgumentParser(description="Replay CSV rows locally. Output JSON lines to stdout.")
    parser.add_argument("csv")
    parser.add_argument("--simulate",action="store_true")
    args=parser.parse_args()
    study=Study(enabled=args.simulate)
    with open(args.csv,encoding="utf-8-sig",newline="") as stream:
        for row in csv.DictReader(stream):
            if row["kind"]!="poll": continue
            try: value=float(row.get("inlet",""))
            except ValueError: value=None
            t=int(row["epoch"])
            action,reason=study.step(t,row.get("mode"),value,epoch(row.get("inlet_time")),
                row.get("fan"),row.get("override")=="1",row.get("heating")=="1",row.get("independent")=="1")
            print(json.dumps(dict(t=t,decision=action,reason=reason)))
