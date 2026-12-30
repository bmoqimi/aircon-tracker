"""Check live SQLite archives and keep 14 daily verified local snapshots."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import time
from zoneinfo import ZoneInfo

from history import ROOT

KEEP = 14
REQUIRED = {"tracker": {"polls", "reports", "marks"},
            "observations": {"samples"}, "thermostat": {"samples"}}


def _reader(path, *, immutable=False):
    uri = path.resolve().as_uri() + "?mode=ro"
    if immutable:
        # Our closed snapshots are standalone files with no WAL.
        uri += "&immutable=1"
    return sqlite3.connect(uri, uri=True, timeout=5)


def _verify(db, tables, *, full=False):
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not tables.issubset(present):
        raise ValueError("Incomplete schema")
    check = "PRAGMA integrity_check(1)" if full else "PRAGMA quick_check(1)"
    if db.execute(check).fetchone() != ("ok",):
        raise sqlite3.DatabaseError("Integrity check failed")


def _copy(source, dest, tables):
    deadline = time.monotonic() + 120

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError("Busy database")

    # Stage on the destination volume. Never copy a live .sqlite file directly:
    # committed values can still be in the write-ahead log.
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        staged = Path(tmp) / "snapshot.sqlite"
        with closing(sqlite3.connect(staged)) as out:
            source.backup(out, pages=256, progress=progress, sleep=0.1)
            if out.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                raise sqlite3.DatabaseError("Cannot finalize snapshot")
        with closing(_reader(staged, immutable=True)) as reopened:
            _verify(reopened, tables, full=True)
        staged.replace(dest)


def _daily(path, tables, day):
    folder = path.parent / "backups"
    dest = folder / f"{path.stem}-{day}.sqlite"
    with closing(_reader(path)) as source:
        _verify(source, tables)
        folder.mkdir(exist_ok=True)
        if dest.exists():
            with closing(_reader(dest, immutable=True)) as saved:
                _verify(saved, tables)
        else:
            _copy(source, dest, tables)
    # Prune only managed files, and only after checking today's copy.
    pattern = path.stem + "-[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].sqlite"
    old = sorted(p for p in folder.glob(pattern) if p.name < dest.name and not p.is_symlink())
    for expired in old[:max(0, len(old) - KEEP + 1)]:
        expired.unlink()
    return {"status": "ok", "backup_date": day, "bytes": dest.stat().st_size}


def maintain(root=ROOT, *, today=None):
    """JSON-safe health summary. No paths, identifiers, payloads or exception text."""
    day = (today or datetime.now(ZoneInfo("Europe/Madrid")).date()).isoformat()
    result = {"status": "ok", "databases": {}}
    for name, tables in REQUIRED.items():
        path = Path(root) / (name + ".sqlite")
        try:
            if not path.is_file():
                if name != "tracker":
                    continue
                raise FileNotFoundError()
            result["databases"][name] = _daily(path, tables, day)
        except (OSError, sqlite3.Error, ValueError) as exc:
            result["status"] = "degraded"
            result["databases"][name] = {"status": "error", "reason": type(exc).__name__}
    return result


if __name__ == "__main__":
    report = maintain()
    print(json.dumps(report))
    raise SystemExit(int(report["status"] != "ok"))
