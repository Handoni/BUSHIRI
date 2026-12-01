"""Cancel an armed shutdown after any user input or loss of observation."""
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import time
import uuid

from common import read_json, write_json


IDLE_SECONDS = 30 * 60
MAX_HOST_GAP = 30
MAX_DESKTOP_GAP = 12


class Session(ctypes.Structure):
    _fields_ = [("id", w.DWORD), ("station", w.LPWSTR), ("state", ctypes.c_int)]


class Info(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("id", w.DWORD),
                ("counters", w.DWORD * 6), ("station", w.WCHAR * 32),
                ("domain", w.WCHAR * 17), ("user", w.WCHAR * 21),
                ("connected", ctypes.c_int64), ("disconnected", ctypes.c_int64),
                ("input", ctypes.c_int64), ("logon", ctypes.c_int64), ("now", ctypes.c_int64)]


class LastInput(ctypes.Structure):
    _fields_ = [("size", w.UINT), ("tick", w.DWORD)]


class DesktopInputMonitor:
    """Record the input timestamp for this desktop; Windows isolates it by session."""

    def __init__(self, data_dir):
        self.directory = Path(data_dir)
        self.session = w.DWORD()
        self.ready = ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(self.session))
        self.last_write = 0.0
        self.last_observation = None
        self.last_input = None
        self.changes = 0
        self.epoch = uuid.uuid4().hex

    def observe(self):
        if not self.ready or not self.session.value:
            return
        now = time.time()
        last = LastInput(ctypes.sizeof(LastInput), 0)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
            self.last_observation = None
            return
        if self.last_observation is None or not 0 <= now - self.last_observation < MAX_DESKTOP_GAP:
            self.epoch = uuid.uuid4().hex
            self.last_write = 0
        self.last_observation = now
        if last.tick != self.last_input:
            self.changes += 1
        if last.tick == self.last_input and now - self.last_write < 3:
            return
        try:
            write_json(self.directory / f"desktop-input-{self.session.value}.json",
                       {"at": now, "epoch": self.epoch, "input": last.tick, "changes": self.changes})
        except OSError:
            self.last_observation = None
            return
        self.last_input, self.last_write = last.tick, now


def session_snapshot(data_dir, now):
    """Return comparable session/input markers and the oldest observation time."""
    api = ctypes.WinDLL("wtsapi32", use_last_error=True)
    sessions = ctypes.POINTER(Session)()
    count = w.DWORD()
    api.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    if not api.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(sessions), ctypes.byref(count)):
        return None
    markers, observed = {}, now
    try:
        for i in range(count.value):
            session = sessions[i]
            if session.id == 0 or session.state == 6:  # service session or listener
                continue
            data = ctypes.c_void_p()
            size = w.DWORD()
            if not api.WTSQuerySessionInformationW(None, session.id, 24, ctypes.byref(data), ctypes.byref(size)):
                return None
            try:
                if size.value < ctypes.sizeof(Info):
                    return None
                info = ctypes.cast(data, ctypes.POINTER(Info)).contents
                if not info.user:
                    continue
                if not info.logon or session.state not in (0, 1, 4):
                    return None
                marker = [session.state, info.logon, info.connected, info.disconnected, info.input]
                if not info.input and session.state != 4:
                    desktop = read_json(Path(data_dir) / f"desktop-input-{session.id}.json")
                    if (not isinstance(desktop, dict) or not desktop.get("epoch")
                            or type(desktop.get("input")) is not int
                            or type(desktop.get("changes")) is not int
                            or not 0 <= now - desktop["at"] <= MAX_DESKTOP_GAP):
                        return None
                    marker.extend([desktop["epoch"], desktop["input"], desktop["changes"]])
                    observed = min(observed, desktop["at"])
                markers[str(session.id)] = marker
            finally:
                api.WTSFreeMemory(data)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    finally:
        api.WTSFreeMemory(sessions)
    # Without a connected user session, input on the sign-in screen is unknown.
    if any(marker[0] in (0, 1) for marker in markers.values()):
        return markers, observed
    return None


def arm_idle(stop_id, data_dir):
    now = time.time()
    snapshot = session_snapshot(data_dir, now)
    if snapshot is None:
        return None
    return {"id": stop_id, "since": now, "checked": now, "sessions": snapshot[0]}


def idle_decision(record, data_dir):
    """Caller persists the updated record on wait and clears it on cancel/shutdown."""
    now = time.time()
    if (not isinstance(record, dict) or not record.get("sessions")
            or not isinstance(record.get("since"), (int, float))
            or not isinstance(record.get("checked"), (int, float))
            or not record["since"] <= record["checked"] <= now
            or now - record["checked"] > MAX_HOST_GAP):
        return "cancel"
    snapshot = session_snapshot(data_dir, now)
    if snapshot is None or snapshot[0] != record["sessions"]:
        return "cancel"
    record["checked"] = now
    return "shutdown" if snapshot[1] - record["since"] >= IDLE_SECONDS else "wait"
