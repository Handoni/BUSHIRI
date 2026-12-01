"""Cancel an armed shutdown after any user input or loss of observation."""
import ctypes
from ctypes import wintypes as w
import os
from pathlib import Path
import time
import uuid

from common import read_json, write_json


IDLE_SECONDS = 5 * 60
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


class DesktopInputMonitor:
    """Publish device activity and continuity from the interactive console session."""

    def __init__(self, data_dir, window):
        from raw_input import RawInput, desktop_visible
        self.directory = Path(data_dir)
        self.session = w.DWORD()
        self.desktop_visible = desktop_visible
        self.raw = None
        if ctypes.windll.kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(self.session)) and self.session.value:
            try:
                self.raw = RawInput(window)
            except OSError:
                pass  # Keep the game console usable; the host cannot arm without fresh observations.
        self.last_write = 0.0
        self.last_observation = None
        self.last_input = None
        self.errors = 0
        self.epoch = uuid.uuid4().hex

    def observe(self):
        if self.raw is None:
            return
        now = time.time()
        path = self.directory / f"desktop-input-{self.session.value}.json"
        if not self.desktop_visible():
            if self.last_observation is not None:
                write_json(path, None)
            self.last_observation = None
            return
        if (self.last_observation is None or self.errors != self.raw.errors
                or not 0 <= now - self.last_observation < MAX_DESKTOP_GAP):
            self.epoch = uuid.uuid4().hex
            self.last_write = 0
        self.errors = self.raw.errors
        self.last_observation = now
        latest = (self.raw.keyboard, self.raw.mouse)
        if latest == self.last_input and now - self.last_write < 3:
            return
        try:
            write_json(path, {"at": now, "epoch": self.epoch, "keyboard": latest[0], "mouse": latest[1]})
        except OSError:
            self.last_observation = None
            return
        self.last_input, self.last_write = latest, now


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
                marker = [session.state, info.logon, info.connected, info.disconnected]
                if session.state != 4:
                    desktop = read_json(Path(data_dir) / f"desktop-input-{session.id}.json")
                    if (not isinstance(desktop, dict) or not desktop.get("epoch")
                            or not all(isinstance(desktop.get(k), (float, int))
                                       and 0 <= desktop[k] <= desktop["at"] for k in ("keyboard", "mouse"))
                            or not 0 <= now - desktop["at"] <= MAX_DESKTOP_GAP):
                        return None
                    marker.extend([desktop["epoch"], desktop["keyboard"], desktop["mouse"]])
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
    if snapshot is None or snapshot[0].keys() != record["sessions"].keys():
        return "cancel"
    for session, marker in snapshot[0].items():
        baseline = record["sessions"][session]
        if not isinstance(baseline, list) or marker[:5] != baseline[:5]:
            return "cancel"
        if any(event >= record["since"] for event in marker[5:]):
            return "cancel_input"
    record["checked"] = now
    return "shutdown" if snapshot[1] - record["since"] >= IDLE_SECONDS else "wait"
