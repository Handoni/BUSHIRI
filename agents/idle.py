"""Read human-session idle times, including from a non-interactive startup task."""
import ctypes
from ctypes import wintypes as w
import time


class Session(ctypes.Structure):
    _fields_ = [("id", w.DWORD), ("station", w.LPWSTR), ("state", ctypes.c_int)]


class Info(ctypes.Structure):
    _fields_ = [("state", ctypes.c_int), ("id", w.DWORD),
                ("counters", w.DWORD * 6), ("station", w.WCHAR * 32),
                ("domain", w.WCHAR * 17), ("user", w.WCHAR * 21),
                ("connected", ctypes.c_int64), ("disconnected", ctypes.c_int64),
                ("input", ctypes.c_int64), ("logon", ctypes.c_int64), ("now", ctypes.c_int64)]


def all_sessions_idle(seconds):
    api = ctypes.WinDLL("wtsapi32", use_last_error=True)
    sessions = ctypes.POINTER(Session)()
    count = w.DWORD()
    api.WTSFreeMemory.argtypes = [ctypes.c_void_p]
    if not api.WTSEnumerateSessionsW(None, 0, 1, ctypes.byref(sessions), ctypes.byref(count)):
        return False
    try:
        for i in range(count.value):
            session = sessions[i]
            if session.id == 0 or session.state not in (0, 1, 4):
                continue
            data = ctypes.c_void_p()
            size = w.DWORD()
            if not api.WTSQuerySessionInformationW(None, session.id, 24, ctypes.byref(data), ctypes.byref(size)):
                return False
            try:
                if size.value < ctypes.sizeof(Info):
                    return False
                info = ctypes.cast(data, ctypes.POINTER(Info)).contents
                if not info.user:
                    continue
                last = max(info.input, info.logon, info.connected, info.disconnected)
                if info.now <= 0 or last <= 0 or (info.now - last) / 10_000_000 < seconds:
                    return False
                # Some Windows builds report LastInputTime as zero after login.
                # An unknown last-input time must not authorize a power action.
                if not info.input and session.state != 4:
                    return False
            finally:
                api.WTSFreeMemory(data)
        return True
    finally:
        api.WTSFreeMemory(sessions)


def eligible(since, now=None):
    now = time.time() if now is None else now
    return since is not None and now - since >= 1800 and all_sessions_idle(1800)
