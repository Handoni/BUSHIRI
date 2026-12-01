"""Windows host agent. A separate supervisor owns Java stdin across poller restarts."""
import argparse
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

from common import poll, read_json, report, settings, write_json
from console_commands import deliver_commands
from minecraft import players
from idle import arm_idle, idle_decision
from presence import watch


def acquire(path):
    import msvcrt
    lock = path.open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        return None
    return lock


def locked(path):
    lock = acquire(path)
    if lock is None:
        return True
    lock.close()
    return False


def game_port(folder):
    props = (folder / "server.properties").read_text(encoding="utf-8-sig")
    for line in props.splitlines():
        if line.startswith("server-port="):
            return int(line.split("=", 1)[1].strip())
    return 25565


def listening(port):
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def start_desktop_console():
    # The supervisor may run before sign-in. The interactive task also runs at logon.
    scheduler = Path(os.environ["SystemRoot"]) / "System32" / "schtasks.exe"
    try:
        subprocess.Popen([str(scheduler), "/Run", "/TN", "BUSHIRI ATM10 Console"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError:
        pass  # A missing desktop viewer must not prevent the dedicated server from starting.


def supervise(config, folder, data, generation):
    lock = acquire(data / "java.lock")
    if lock is None:
        return
    state_file = data / "game.json"

    def state(status, note=None, stop_id=None):
        write_json(state_file, {"generation": generation, "status": status,
                                "note": note, "stop_id": stop_id, "console_input": status == "running"})

    try:
        if listening(game_port(folder)):
            state("unmanaged")
            return
        (data / "java-console.log").write_bytes(b"")
        state("starting")
        start_desktop_console()
        args = Path("libraries/net/neoforged/neoforge/21.1.266/win_args.txt")
        for file in [Path("user_jvm_args.txt"), args]:
            if not (folder / file).is_file():
                raise ValueError("Complete the ATM10 8.6 server pack installation first")
        if "eula=true" not in [line.strip().lower() for line in (folder / "eula.txt").read_text().splitlines()]:
            raise ValueError("Review the Minecraft EULA in the server folder first")
        ready = threading.Event()
        shutdown_log = threading.Event()
        command = [config["java"], "@user_jvm_args.txt", "@" + str(args), "nogui"]
        with subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW) as game:
            def output():
                # The dedicated server also writes its complete log to logs/latest.log.
                with (data / "java-console.log").open("ab") as log:
                    for line in game.stdout:
                        log.write(line)
                        log.flush()
                        if b"Done (" in line and b"For help" in line:
                            ready.set()
                        if b"Stopping server" in line:
                            shutdown_log.set()

            reader = threading.Thread(target=output, daemon=True)
            reader.start()
            announced, stopping = False, False
            processed, pending, sent = None, None, 0.0
            while game.poll() is None:
                if ready.is_set() and not shutdown_log.is_set() and not pending:
                    deliver_commands(data, generation, game.stdin)
                request = read_json(data / "stop.json", {}) or {}
                if (not stopping and ready.is_set() and request.get("generation") == generation
                        and request.get("id") != processed and request.get("expires", 0) > time.time() * 1000):
                    processed = request["id"]
                    count = players(game_port(folder))
                    if count != 0:
                        state("running", "인원 확인 실패 · 종료 취소" if count is None else "접속자가 있어 종료 취소", processed)
                    else:
                        # The authoritative selector and stop run together on the server thread.
                        try:
                            game.stdin.write(b"execute unless entity @a run stop\n")
                            game.stdin.flush()
                        except OSError:
                            if game.poll() is None:
                                raise
                        pending, sent = processed, time.monotonic()
                if pending and shutdown_log.is_set() and not stopping:
                    stopping = True
                    state("stopping", stop_id=pending)
                elif pending and not stopping and time.monotonic() - sent > 12:
                    state("running", "접속자가 있어 종료 취소" if players(game_port(folder)) else "인원 확인 실패 · 종료 취소", pending)
                    pending = None
                if not stopping and ready.is_set() and not announced:
                    state("running")
                    announced = True
                time.sleep(0.5)
            reader.join(5)
            clean_stop = game.returncode == 0 and pending and shutdown_log.is_set()
            note = None
            if clean_stop:
                reservation = arm_idle(pending, data) if config.get("idle_shutdown") else None
                write_json(data / "idle.json", reservation)
                if config.get("idle_shutdown"):
                    note = "게임 정상 종료 · PC 유휴 대기" if reservation else "PC 자동 종료 예약 취소"
            state("stopped" if game.returncode == 0 else "error", note, processed)
    except (OSError, ValueError) as exc:
        state("error")
        (data / "last-error.txt").write_text(str(exc), encoding="utf-8")
    finally:
        lock.close()


def host(config, config_path, folder, data):
    lock = acquire(data / "agent.lock")
    if lock is None:
        raise SystemExit("A host agent is already running")
    threading.Thread(target=watch, args=(config, data), daemon=True, name="ATM10 players").start()
    port = game_port(folder)
    receipt = data / "receipt.json"
    launched = None

    def tick():
        nonlocal launched, reported_game
        game = read_json(data / "game.json", {})
        reported_game = game
        active = locked(data / "java.lock")
        if active:
            status = game.get("status", "starting")
        elif launched is not None and launched.poll() is None:
            status = "starting"
        elif listening(port):
            status = "unmanaged"
        else:
            status = "error" if game.get("status") == "error" else "stopped"
        result = report(config, "host", {"status": status, "generation": game.get("generation") if active else None,
                                         "note": game.get("note"),
                                         "players": players(port) if status == "running" else None})
        intent = result.get("intent")
        idle_file = data / "idle.json"
        idle = read_json(idle_file)
        if idle:
            if intent and intent["action"] == "start":
                write_json(idle_file, None)
            elif locked(data / "java.lock"):
                # The finishing supervisor writes the reservation just before releasing its lock.
                current = read_json(data / "game.json", {})
                if current.get("stop_id") != idle.get("id") or current.get("status") not in ("stopping", "stopped"):
                    write_json(idle_file, None)
            elif listening(port):
                write_json(idle_file, None)
            elif config.get("idle_shutdown") is True and status == "stopped":
                decision = idle_decision(idle, data)
                if decision == "wait":
                    write_json(idle_file, idle)
                else:
                    write_json(idle_file, None)
                    if decision == "shutdown" and not locked(data / "java.lock") and not listening(port):
                        subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/shutdown.exe"),
                                        "/s", "/t", "0"], check=False)
                    elif decision in ("cancel_input", "cancel") and not locked(data / "java.lock"):
                        game["note"] = "입력 감지 · PC 종료 예약 취소" if decision == "cancel_input" else "PC 자동 종료 예약 취소"
                        write_json(data / "game.json", game)
        if not intent or read_json(receipt) == intent["id"]:
            return
        if intent["action"] == "start":
            if status == "stopping":
                return
            if not active and status in ("stopped", "error") and game.get("generation") != intent["id"]:
                launched = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "--config", str(config_path), "--supervise", intent["id"]],
                    cwd=folder, creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif intent["action"] == "stop":
            if game.get("stop_id") == intent["id"]:
                write_json(receipt, intent["id"])
                return
            if active and game.get("generation"):
                write_json(data / "stop.json", {"generation": game["generation"],
                                                "id": intent["id"], "expires": intent["expires"]})
            if active or status == "starting":
                return
        else:
            return
        write_json(receipt, intent["id"])

    def wait_for_state(interval):
        # Wake the cloud reporter as soon as the separate supervisor writes a change.
        end = time.monotonic() + interval
        path = data / "game.json"
        while time.monotonic() < end:
            if read_json(path, {}) != reported_game:
                break
            time.sleep(0.25)

    reported_game = None
    try:
        poll(tick, wait=wait_for_state)
    finally:
        lock.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--supervise")
    args = ap.parse_args()
    if os.name != "nt":
        raise SystemExit("The ATM10 host agent requires Windows.")
    cfgpath = args.config.resolve()
    cfg = settings(cfgpath)
    folder = Path(cfg["server_dir"]).resolve()
    data = cfgpath.parent / "atm10-state"
    data.mkdir(parents=True, exist_ok=True)
    if args.supervise:
        supervise(cfg, folder, data, args.supervise)
    else:
        host(cfg, cfgpath, folder, data)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        import traceback
        if "--config" in sys.argv:
            directory = Path(sys.argv[sys.argv.index("--config") + 1]).resolve().parent
            (directory / "host-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
