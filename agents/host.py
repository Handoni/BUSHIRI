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
from minecraft import players
from idle import eligible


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


def supervise(config, folder, data, generation):
    lock = acquire(data / "java.lock")
    if lock is None:
        return
    state_file = data / "game.json"

    def state(status, note=None, stop_id=None):
        write_json(state_file, {"generation": generation, "status": status,
                                "note": note, "stop_id": stop_id})

    try:
        state("starting")
        if listening(game_port(folder)):
            state("unmanaged")
            return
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
                with (data / "java-console.log").open("wb") as log:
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
            if clean_stop:
                write_json(data / "idle.json", {"since": time.time(), "id": pending})
            state("stopped" if game.returncode == 0 else "error",
                  "게임 정상 종료 · PC 유휴 대기" if clean_stop else None, processed)
    except (OSError, ValueError) as exc:
        state("error")
        (data / "last-error.txt").write_text(str(exc), encoding="utf-8")
    finally:
        lock.close()


def host(config, config_path, folder, data):
    lock = acquire(data / "agent.lock")
    if lock is None:
        raise SystemExit("A host agent is already running")
    port = game_port(folder)
    receipt = data / "receipt.json"
    launched = None

    def tick():
        nonlocal launched
        game = read_json(data / "game.json", {})
        active = locked(data / "java.lock")
        if active:
            status = game.get("status", "starting")
        elif launched is not None and launched.poll() is None:
            status = "starting"
        elif listening(port):
            status = "unmanaged"
        else:
            status = "error" if game.get("status") == "error" else "stopped"
        result = report(config, "host", {"status": status, "note": game.get("note"),
                                         "players": players(port) if status == "running" else None})
        intent = result.get("intent")
        idle_file = data / "idle.json"
        idle = read_json(idle_file)
        if idle:
            if active or listening(port) or (intent and intent["action"] == "start"):
                write_json(idle_file, None)
            elif (config.get("idle_shutdown") is True and status == "stopped"
                  and eligible(idle["since"]) and not locked(data / "java.lock") and not listening(port)):
                power = subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/shutdown.exe"),
                                        "/s", "/t", "0"], check=False)
                if power.returncode == 0:
                    write_json(idle_file, None)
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

    try:
        poll(tick)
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
