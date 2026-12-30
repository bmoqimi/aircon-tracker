"""Opt-in local storage of the two readers' own approved sessions.

Never use an external credential store or export an SDK's entire login response.
Only ciphertext is written. SQLite and the tracker backups stay credential-free.
"""
import json
import os
from pathlib import Path
import tempfile

from history import ROOT


class SessionFile:
    def __init__(self, service, directory=None):
        if service not in ("smartlife", "xiaomi"):
            raise ValueError("Unsupported reader")
        self.service=service
        self.directory=directory
        self.entropy=("EcodanTracker.reader.v1."+service).encode()

    @property
    def path(self):
        directory=self.directory
        if directory is None:
            import win32api, win32security, win32con
            token=win32security.OpenProcessToken(win32api.GetCurrentProcess(),win32con.TOKEN_QUERY)
            try:
                sid=win32security.GetTokenInformation(token,win32security.TokenUser)[0]
            finally:
                token.Close()
            directory=ROOT/"sessions"/win32security.ConvertSidToStringSid(sid)
        return Path(directory)/(self.service+".dpapi")

    def save(self, data):
        import win32crypt
        path=self.path
        blob=win32crypt.CryptProtectData(json.dumps(data).encode(), "Aircon Tracker",
                                         self.entropy, None, None, 1)
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as handle:
            tmp=Path(handle.name)
            try:
                handle.write(blob)
                handle.flush()
                os.fsync(handle.fileno())
            except Exception:
                handle.close()
                tmp.unlink(missing_ok=True)
                raise
        try:
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)

    def load(self):
        import win32crypt
        path=self.path
        if not path.exists():
            return None
        _,plain=win32crypt.CryptUnprotectData(path.read_bytes(), self.entropy, None,None,1)
        return json.loads(plain)

    def clear(self):
        self.path.unlink(missing_ok=True)


def remember(state, payload):
    if not state.get("remember"):
        return
    try:
        state["store"].save(payload)
        state["storage"]="Saved for this Windows user."
    except Exception:
        state["storage"]="Windows could not save the connection. Keep the reader running."


def forget(state):
    if state.get("store") is None:
        return True
    try:
        state["store"].clear()
        return True
    except Exception:
        state["storage"]="Windows could not remove the saved connection. Retry Disconnect."
        return False
