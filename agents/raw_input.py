"""Windows desktop activity. Keep only the time of the last keyboard and mouse event."""
import ctypes
from ctypes import wintypes as w
import time


class Device(ctypes.Structure):
    _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("window", w.HWND)]


class Header(ctypes.Structure):
    _fields_ = [("kind", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("param", w.WPARAM)]


class Mouse(ctypes.Structure):
    _fields_ = [("flags", w.USHORT), ("padding", w.USHORT), ("buttons", w.USHORT),
                ("button_data", w.USHORT), ("raw_buttons", w.ULONG), ("x", w.LONG),
                ("y", w.LONG), ("extra", w.ULONG)]


class MousePacket(ctypes.Structure):
    _fields_ = [("header", Header), ("mouse", Mouse)]


subclass_proc = ctypes.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM,
                                  ctypes.c_size_t, ctypes.c_size_t)
controls = ctypes.WinDLL("comctl32", use_last_error=True)
user = ctypes.WinDLL("user32", use_last_error=True)
controls.SetWindowSubclass.argtypes = [w.HWND, subclass_proc, ctypes.c_size_t, ctypes.c_size_t]
controls.RemoveWindowSubclass.argtypes = [w.HWND, subclass_proc, ctypes.c_size_t]
controls.DefSubclassProc.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
controls.DefSubclassProc.restype = w.LPARAM
user.RegisterRawInputDevices.argtypes = [ctypes.POINTER(Device), w.UINT, w.UINT]
user.GetRawInputData.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT]
user.GetRawInputData.restype = w.UINT
user.OpenInputDesktop.argtypes = [w.DWORD, w.BOOL, w.DWORD]
user.OpenInputDesktop.restype = w.HANDLE
user.GetUserObjectInformationW.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                          w.DWORD, ctypes.POINTER(w.DWORD)]
user.CloseDesktop.argtypes = [w.HANDLE]


def desktop_visible():
    desktop = user.OpenInputDesktop(0, False, 1)  # DESKTOP_READOBJECTS
    if not desktop:
        return False
    try:
        name = ctypes.create_unicode_buffer(256)
        needed = w.DWORD()
        return bool(user.GetUserObjectInformationW(desktop, 2, name, ctypes.sizeof(name),
                                                   ctypes.byref(needed)) and name.value.lower() == "default")
    finally:
        user.CloseDesktop(desktop)


def read_packet(handle, command, target):
    size = w.UINT(ctypes.sizeof(target))
    copied = user.GetRawInputData(handle, command, ctypes.byref(target), ctypes.byref(size),
                                  ctypes.sizeof(Header))
    if copied != ctypes.sizeof(target):
        raise ctypes.WinError(ctypes.get_last_error())


class RawInput:
    def __init__(self, window):
        self.keyboard = self.mouse = 0.0
        self.errors = 0
        self.absolute_positions = {}
        self.callback = subclass_proc(self.message)
        if not controls.SetWindowSubclass(window, self.callback, 1, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        # RIDEV_INPUTSINK receives both device classes while the console is hidden.
        devices = (Device * 2)(Device(1, 6, 0x100, window), Device(1, 2, 0x100, window))
        if not user.RegisterRawInputDevices(devices, len(devices), ctypes.sizeof(Device)):
            error = ctypes.get_last_error()
            controls.RemoveWindowSubclass(window, self.callback, 1)
            raise ctypes.WinError(error)

    def device_activity(self, handle):
        header = Header()
        read_packet(handle, 0x10000005, header)  # RID_HEADER only for keyboards
        if not header.device:
            return None
        if header.kind == 1:
            return "keyboard"
        if header.kind != 0:
            return None
        packet = MousePacket()
        read_packet(handle, 0x10000003, packet)  # RID_INPUT
        mouse = packet.mouse
        if mouse.flags & 1:
            position = (mouse.x, mouse.y)
            moved = self.absolute_positions.get(header.device) != position
            self.absolute_positions[header.device] = position
        else:
            moved = mouse.x != 0 or mouse.y != 0
        return "mouse" if mouse.buttons or moved else None

    def message(self, window, message, wparam, lparam, subclass_id, reference):
        if message == 0x00FF:  # WM_INPUT
            try:
                kind = self.device_activity(lparam)
                if kind:
                    # Use the message's arrival time even if the GUI thread was briefly busy.
                    age_ms = (ctypes.windll.kernel32.GetTickCount() - user.GetMessageTime()) & 0xffffffff
                    setattr(self, kind, time.time() - age_ms / 1000)
            except Exception:
                # A missed packet makes continuity unknown for any outstanding reservation.
                self.errors += 1
        return controls.DefSubclassProc(window, message, wparam, lparam)
