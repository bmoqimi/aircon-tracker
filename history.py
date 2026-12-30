"""Local read-only telemetry archive. All poll times are UTC epoch seconds."""
import json, os, sqlite3, time
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent / "private-data"
DAYS = max(1, int(os.getenv("ECODAN_DAYS","400")))

def epoch(s):
    try:
        dt=datetime.fromisoformat(str(s).replace("Z","+00:00"))
        return int(dt.timestamp()) if dt.tzinfo else None
    except (ValueError,TypeError,OverflowError,OSError):
        return None

def reversed_pair(db,src):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bedroom_reversed'").fetchone():
        return False
    return bool(db.execute("SELECT 1 FROM bedroom_reversed JOIN bedroom_binding USING(src,digest) WHERE src=?",(src,)).fetchone())


def physical_positions(db,src,points):
    # The original device assignment stays immutable for deduplication and backfills.
    if reversed_pair(db,src):
        for point in points:
            metric=point["metric"]
            if metric.startswith("xiaomi_floor_"):
                point["metric"]=metric.replace("xiaomi_floor_","xiaomi_ceiling_",1)
            elif metric.startswith("xiaomi_ceiling_"):
                point["metric"]=metric.replace("xiaomi_ceiling_","xiaomi_floor_",1)
    return [p for p in points if p["metric"]!="xiaomi_reverse_binding"]


class History:
    def __init__(self,path=ROOT/"tracker.sqlite"):
        if path!=":memory:": Path(path).parent.mkdir(exist_ok=True,parents=True)
        # Multiple independent readers and collectors share the same WAL.
        self.db=sqlite3.connect(path,timeout=10)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS polls(src TEXT,t INTEGER,observed INTEGER,payload TEXT,PRIMARY KEY(src,t));
        CREATE TABLE IF NOT EXISTS reports(src TEXT,metric TEXT,stamp TEXT,t INTEGER,value REAL,received INTEGER,PRIMARY KEY(src,metric,stamp));
        CREATE INDEX IF NOT EXISTS report_range ON reports(src,coalesce(t,received));
        CREATE TABLE IF NOT EXISTS marks(src TEXT,t INTEGER,PRIMARY KEY(src,t));
        """)
        self.clean_at=0

    def add(self,src,rows):
        now=int(time.time())
        with self.db:
            for row in rows:
                t=row["t"]
                self.db.execute("INSERT OR IGNORE INTO polls VALUES(?,?,?,?)",
                    (src,t,epoch(row.get("device_time")),json.dumps(row,allow_nan=False)))
            if now>=self.clean_at:
                for table,col in [("polls","t"),("reports","coalesce(t,received)"),("marks","t")]:
                    self.db.execute(f"DELETE FROM {table} WHERE {col}<?",(now-DAYS*86400,))
                self.clean_at=now+3600

    def series(self,src,name,points):
        import math
        items=[]
        for point in points:
            if hasattr(point,"model_dump"): point=point.model_dump()
            try:
                stamp=str(point["time"])
                datetime.fromisoformat(stamp.replace("Z","+00:00"))
                value=float(point["value"])
                if math.isfinite(value):
                    items.append((src,name,stamp,epoch(stamp),value,int(time.time())))
            except (TypeError,KeyError,ValueError,OverflowError): continue
        with self.db:
            self.db.executemany("INSERT OR REPLACE INTO reports VALUES(?,?,?,?,?,?)",items)
        return len(items)

    def read(self,src,start,end):
        rows=[json.loads(r[0]) for r in self.db.execute("SELECT payload FROM polls WHERE src=? AND t BETWEEN ? AND ? ORDER BY t",(src,start,end))]
        points=[dict(r) for r in self.db.execute("SELECT metric,t,value,stamp FROM reports WHERE src=? AND coalesce(t,received) BETWEEN ? AND ? ORDER BY t",(src,start,end))]
        marks=[r[0] for r in self.db.execute("SELECT t FROM marks WHERE src=? AND t BETWEEN ? AND ? ORDER BY t DESC",(src,start,end))]
        return rows,physical_positions(self.db,src,points),marks

    def mark(self,src,t):
        with self.db: self.db.execute("INSERT OR IGNORE INTO marks VALUES(?,?)",(src,t))
