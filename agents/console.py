"""Show the dedicated server's live console in the signed-in Windows session."""
import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText
from console_commands import submit_command
from idle import DesktopInputMonitor


STATUS = {"starting": "시작 중", "running": "실행 중", "stopping": "저장·종료 중",
          "stopped": "종료됨", "error": "오류", "unmanaged": "별도로 실행 중"}
CHUNK = 64 * 1024


def supervisor_active(data):
    # The supervisor holds an exclusive Windows byte-range lock on offset zero.
    # Reading the locked byte observes the supervisor without acquiring its lock.
    try:
        with (data / "java.lock").open("rb", buffering=0) as lock:
            lock.read(1)
    except PermissionError:
        return True
    except FileNotFoundError:
        pass
    return False


def desktop_event():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateEventW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateEventW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    event = kernel.CreateEventW(None, False, False, r"Local\BUSHIRI.ATM10.Console.Show")
    if not event:
        raise ctypes.WinError(ctypes.get_last_error())
    return kernel, event, ctypes.get_last_error() == 183


class Console:
    def __init__(self, root, data):
        self.root = root
        self.data = data
        self.generation = None
        self.offset = 0
        self.visible = False
        self.input_enabled = False
        root.withdraw()
        root.geometry("980x520")
        root.minsize(440, 220)
        root.protocol("WM_DELETE_WINDOW", self.hide)
        controls = ttk.Frame(root, padding=8)
        controls.pack(side="bottom", fill="x")
        ttk.Label(controls, text="서버 명령").pack(side="left", padx=(0, 8))
        self.command = tk.StringVar(master=root)
        self.entry = ttk.Entry(controls, textvariable=self.command, state="disabled")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", self.send)
        self.send_button = ttk.Button(controls, text="전송", command=self.send, state="disabled")
        self.send_button.pack(side="left", padx=(8, 0))
        self.log = ScrolledText(root, bg="#171a1e", fg="#e3e7ed", insertbackground="white",
                                font=("Consolas", 10), wrap="none", padx=12, pady=10,
                                state="disabled")
        self.log.pack(fill="both", expand=True)

    def send(self, _event=None):
        command = self.command.get().strip()
        if self.input_enabled and command:
            try:
                submit_command(self.data, self.generation, command)
            except (ValueError, OSError) as error:
                self.append(f"[콘솔] {error}\n")
            else:
                self.append(f"> {command}\n")
                self.command.set("")
        return "break"

    def hide(self):
        self.visible = False
        self.root.withdraw()

    def show(self):
        self.visible = True
        self.root.deiconify()
        self.root.lift()

    def tail(self):
        with (self.data / "java-console.log").open("rb") as stream:
            size = stream.seek(0, 2)
            if size < self.offset:
                self.offset = 0
            if size == self.offset:
                return
            start = max(self.offset, size - CHUNK)
            stream.seek(start)
            if start != self.offset:
                stream.readline()
            chunk = stream.read(CHUNK)
            end = chunk.rfind(b"\n") + 1
            if end == 0:
                self.offset = stream.tell() if len(chunk) == CHUNK else stream.tell() - len(chunk)
                return
            self.offset = stream.tell() - len(chunk) + end
        self.append(chunk[:end].decode("utf-8", errors="replace").replace("\r\n", "\n"))

    def append(self, lines):
        follow = self.log.compare("end-1c", "==", "1.0") or self.log.yview()[1] >= 0.995
        self.log.configure(state="normal")
        self.log.insert("end", lines)
        excess = int(self.log.index("end-1c").split(".")[0]) - 800
        if excess > 0:
            self.log.delete("1.0", f"{excess + 1}.0")
        if follow:
            self.log.after_idle(lambda: self.log.see("end"))
        self.log.configure(state="disabled")

    def refresh(self, requested):
        try:
            state = json.loads((self.data / "game.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        status = state.get("status", "stopped")
        active = status in ("starting", "running", "stopping") and supervisor_active(self.data)
        if not active and status in ("starting", "running", "stopping"):
            status = "stopped"
        self.root.title("BUSHIRI · ATM10 서버 콘솔 — " + STATUS.get(status, status))
        generation = state.get("generation")
        self.input_enabled = bool(active and status == "running" and generation and
                                  state.get("console_input") is True)
        control_state = "normal" if self.input_enabled else "disabled"
        self.entry.configure(state=control_state)
        self.send_button.configure(state=control_state)
        if active and generation != self.generation:
            self.generation = generation
            self.command.set("")
            self.offset = 0
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            self.log.configure(state="disabled")
            self.show()
        elif requested:
            self.show()
        if self.visible:
            try:
                self.tail()
            except OSError:
                pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--show", action="store_true")
    args = parser.parse_args()
    kernel, event, exists = desktop_event()
    try:
        if exists:
            if args.show:
                kernel.SetEvent(event)
            return
        root = tk.Tk()
        console = Console(root, args.state_dir)
        inputs = DesktopInputMonitor(args.state_dir, root.winfo_id())
        inputs.observe()
        console.refresh(args.show)

        def tick():
            try:
                inputs.observe()
                console.refresh(kernel.WaitForSingleObject(event, 0) == 0)
            finally:
                root.after(1000, tick)

        root.after(1000, tick)
        root.mainloop()
    finally:
        kernel.CloseHandle(event)


if __name__ == "__main__":
    main()
