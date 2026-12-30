"""Offline simulation. No device I/O, controller or actuator code."""
import argparse
import csv
import json
import math
from dataclasses import dataclass, field

from history import epoch

INTERRUPTIONS = {"Hot water", "Defrost reported", "Possible defrost"}
HEATING_MODES = INTERRUPTIONS | {"Space heating", "Idle", "Standby"}
RUNNING_FANS = {"auto", "low", "medium", "high"}


def valid_inlet(value):
    return type(value) in (float, int) and -10 < value < 95 and math.isfinite(value)


@dataclass
class Study:
    low: float = 28
    high: float = 32
    delay: int = 120
    stale: int = 105
    enabled: bool = False
    restore_delay: int | None = None
    candidate: str = field(default="", init=False)
    since: int = field(default=0, init=False)
    last: int = field(default=0, init=False)
    last_inlet: int = field(default=0, init=False)
    inhibited: bool = field(default=False, init=False)
    original: str = field(default="", init=False)

    def __post_init__(self):
        if self.restore_delay is None:
            self.restore_delay = self.delay
        if not (0 < self.low < self.high < 90 and self.delay >= 0
                and self.restore_delay >= 0 and self.stale > 0):
            raise ValueError("Check thresholds and timing")

    def abstain(self, reason):
        self.candidate = self.original = ""
        self.since = self.last_inlet = 0
        self.inhibited = False
        return "ABSTAIN", reason

    def step(self, t, mode, inlet, observed, fan=None, override=False,
             heating=False, independent=False):
        previous_t, self.last = self.last, t
        if self.enabled is not True or override:
            return self.abstain("disabled or manual override")
        if heating is not True or mode not in HEATING_MODES:
            return self.abstain("unknown, cooling or protected operating mode")
        if independent is not True or fan not in RUNNING_FANS:
            return self.abstain("independent fan operation or running speed unverified")
        if self.original and fan != self.original:
            return self.abstain("fan setting changed during study")
        if not observed or not 0 <= t - observed <= self.stale:
            return self.abstain("missing or stale inlet timestamp")
        if not valid_inlet(inlet):
            return self.abstain("missing or invalid inlet")
        if previous_t and not 0 < t - previous_t <= self.stale:
            return self.abstain("sample gap")
        if self.last_inlet and not 0 <= observed - self.last_inlet <= self.stale:
            return self.abstain("inlet gap or time reversal")
        if self.last_inlet == observed:
            return "WAIT", "no new sensor observation"
        self.last_inlet = observed
        target = "hold"
        if inlet < self.low and not self.inhibited:
            target = "inhibit"
        elif inlet > self.high and mode == "Space heating" and self.inhibited:
            target = "restore"
        if target != self.candidate:
            self.candidate = target
            self.since = observed
        delay = self.restore_delay if target == "restore" else self.delay
        if target == "hold" or observed - self.since < delay:
            return "WAIT", "hysteresis, mode or delay"
        self.candidate = ""
        self.inhibited = target == "inhibit"
        if self.inhibited:
            self.original = fan
            return "WOULD_INHIBIT", "low measured inlet during " + mode
        previous, self.original = self.original, ""
        return "WOULD_RESTORE", previous


def replay(stream, study):
    for row in csv.DictReader(stream):
        if row.get("kind") != "poll":
            continue
        try:
            value = float(row.get("inlet", ""))
        except (TypeError, ValueError):
            value = None
        t = int(row["epoch"])
        decision, reason = study.step(
            t, row.get("mode"), value, epoch(row.get("inlet_time")),
            row.get("fan"), row.get("override", "0") != "0",
            row.get("heating") == "1", row.get("independent") == "1")
        yield dict(t=t, decision=decision, reason=reason)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Replay offline CSV observations as JSON lines.")
    parser.add_argument("csv")
    parser.add_argument("--simulate", action="store_true")
    parser.add_argument("--low", type=float, default=28)
    parser.add_argument("--high", type=float, default=32)
    parser.add_argument("--delay", type=int, default=120)
    parser.add_argument("--restore-delay", type=int, default=None)
    parser.add_argument("--stale", type=int, default=105)
    args = parser.parse_args()
    study = Study(args.low, args.high, args.delay, args.stale,
                  args.simulate, args.restore_delay)
    with open(args.csv, encoding="utf-8-sig", newline="") as stream:
        for record in replay(stream, study):
            print(json.dumps(record))
