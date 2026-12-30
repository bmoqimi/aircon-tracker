"""Materialize read-only heating analyses without attaching to a cloud session."""

import argparse
import json
from pathlib import Path
import sqlite3
import time

from events import GAP, HEAT, WEATHER_AGE, WINDOW, analyze
from history import ROOT

DB = ROOT / "tracker.sqlite"
VERSION = 4  # Increase on a change to classification or raw signal semantics.
TABLES = ("polls", "marks", "reports")
SCHEMA = """
CREATE TABLE IF NOT EXISTS derived_events (
    src TEXT, start INTEGER, kind TEXT, payload TEXT NOT NULL,
    PRIMARY KEY(src,start,kind)
);
CREATE INDEX IF NOT EXISTS derived_compressors ON derived_events(src,start)
    WHERE kind IN ('Compressor running', 'Compressor start');
CREATE TABLE IF NOT EXISTS event_checkpoints (
    src TEXT PRIMARY KEY, version INTEGER, signature TEXT
);
"""


def _dirty_time(db, src, old, new):
    """History only appends polls/marks, replaces reports and expires old data."""
    dirty = []
    for table in TABLES:
        if old.get(table) == new.get(table):
            continue
        if not old.get(table) or not new.get(table):
            return None
        n, first, _, tail = old[table]
        count, earliest, _, current = new[table]
        if current <= tail or earliest != first or count < n:
            return None
        # A late report or marker can precede the most recent polling window.
        added, t = db.execute(
            f"SELECT COUNT(*),MIN(t) FROM {table} WHERE rowid>? AND src=?", (tail, src)
        ).fetchone()
        if t is None or (table != "reports" and n + added != count):
            return None
        dirty.append(t)
    return min(dirty, default=None)


def _checkpoint(db, src, dirty):
    """Replay after a known heating period, avoiding cuts inside compressor runs."""
    if dirty is None:
        return None
    periods = db.execute(
        "SELECT payload FROM derived_events WHERE src=? AND start<? AND kind=? ORDER BY start DESC",
        (src, dirty - GAP, HEAT),
    )
    for (payload,) in periods:
        row = json.loads(payload)
        if row["open"] or row["end"] >= dirty - GAP:
            continue
        anchor = row["end"] + 1
        previous = db.execute(
            "SELECT payload FROM derived_events WHERE src=? AND start<? "
            "AND kind IN ('Compressor running', 'Compressor start') ORDER BY start DESC LIMIT 1",
            (src, anchor),
        ).fetchone()
        if previous is None or json.loads(previous[0])["end"] < anchor:
            return anchor
    return None


def _read(db, src, cut):
    # Include context before the write boundary for the first transition and stamp checks.
    since = cut - WINDOW - 5 * GAP if cut is not None else -(2**62)
    rows = [
        json.loads(r[0])
        for r in db.execute(
            "SELECT payload FROM polls WHERE src=? AND t>=? ORDER BY t", (src, since)
        )
    ]
    points = [
        dict(metric=k, t=t, value=v)
        for k, t, v in db.execute(
            "SELECT metric,t,value FROM reports WHERE src=? AND t>=?", (src, since - WEATHER_AGE)
        )
    ]
    if cut is not None:
        previous=db.execute("SELECT t,value FROM reports WHERE src=? AND metric='xiaomi_placement_verified' AND t<? ORDER BY t DESC LIMIT 1",(src,since-WEATHER_AGE)).fetchone()
        if previous:
            points.append(dict(metric="xiaomi_placement_verified",t=previous[0],value=previous[1]))
    marks = [r[0] for r in db.execute("SELECT t FROM marks WHERE src=? AND t>=?", (src, since))]
    from history import physical_positions
    return rows, physical_positions(db,src,points), marks


def _refresh_source(db, src, force):
    # Hold a read snapshot only until data is copied. Cloud polling continues under WAL.
    db.execute("BEGIN")
    try:
        version = db.execute(
            "SELECT version,signature FROM event_checkpoints WHERE src=?", (src,)
        ).fetchone()
        old = json.loads(version[1]) if version and version[0] == VERSION and not force else {}
        new = {}
        for table in TABLES:
            sig = db.execute(
                f"SELECT COUNT(*),MIN(t),MAX(t),MAX(rowid) FROM {table} WHERE src=?", (src,)
            ).fetchone()
            if sig[0]:
                new[table] = list(sig)
        if old and new == old:
            return False
        dirty = _dirty_time(db, src, old, new)
        cut = _checkpoint(db, src, dirty - WINDOW if dirty is not None else None)
        inputs = _read(db, src, cut)
    finally:
        db.rollback()
    result = analyze(*inputs)
    changes = []
    for group in ("events", "incidents", "candidates", "mode_reports"):
        for record in result[group]:
            t = record.get("start", record.get("t"))
            if cut is None or t >= cut:
                changes.append(
                    (src, t, record.get("kind", "Cold air"), json.dumps(record, allow_nan=False))
                )
    with db:
        db.execute("BEGIN IMMEDIATE")
        # A second worker may have finished while the analysis was running.
        if (
            db.execute(
                "SELECT version,signature FROM event_checkpoints WHERE src=?", (src,)
            ).fetchone()
            != version
        ):
            return False
        if cut is None:
            db.execute("DELETE FROM derived_events WHERE src=?", (src,))
        else:
            db.execute("DELETE FROM derived_events WHERE src=? AND start>=?", (src, cut))
        db.executemany("INSERT INTO derived_events VALUES(?,?,?,?)", changes)
        if new:
            db.execute(
                "INSERT OR REPLACE INTO event_checkpoints VALUES(?,?,?)",
                (src, VERSION, json.dumps(new, sort_keys=True)),
            )
        else:
            db.execute("DELETE FROM event_checkpoints WHERE src=?", (src,))
    return True


def refresh(path=DB, *, force=False):
    """Rebuild changed event tails. Returns counts only. Intended for asyncio.to_thread."""
    result = dict(sources=0, updated=0, events=0, busy=False)
    if not Path(path).is_file():
        return result
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=rw", uri=True, timeout=2)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(TABLES) <= tables:
            return result
        db.executescript(SCHEMA)
        sources = {
            s
            for table in (*TABLES, "event_checkpoints", "derived_events")
            for (s,) in db.execute(f"SELECT DISTINCT src FROM {table}")
        }
        result["sources"] = len(sources)
        for src in sources:
            if _refresh_source(db, src, force):
                result["updated"] += 1
        result["events"] = db.execute("SELECT COUNT(*) FROM derived_events").fetchone()[0]
    except sqlite3.OperationalError as exc:
        if getattr(exc, "sqlite_errorcode", None) not in (
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED,
        ):
            raise
        result["busy"] = True
    finally:
        db.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Run once (default)")
    mode.add_argument("--watch", action="store_true", help="Run every five minutes")
    parser.add_argument(
        "--rebuild", action="store_true", help="Recompute all history on the first pass"
    )
    args = parser.parse_args()
    while True:
        print(json.dumps(refresh(force=args.rebuild)), flush=True)
        args.rebuild = False
        if not args.watch:
            break
        time.sleep(300)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
