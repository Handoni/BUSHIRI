"""Local desktop input for the supervised server generation that the user sees."""
import time
import uuid

from common import read_json, write_json


def normalized(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("명령어를 입력하세요.")
    if len(text) > 8192 or any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError("한 줄의 명령어만 입력할 수 있습니다.")
    command = text.strip().removeprefix("/").strip()
    if not command:
        raise ValueError("명령어를 입력하세요.")
    return command


def submit_command(data, generation, text):
    command = normalized(text)
    state = read_json(data / "game.json", {})
    if (not generation or state.get("generation") != generation or
            state.get("status") != "running" or not state.get("console_input")):
        raise ValueError("서버가 명령을 받을 준비가 되면 다시 입력하세요.")
    now = time.time()
    identifier = f"{time.time_ns()}-{uuid.uuid4().hex}"
    if command in ("stop", "minecraft:stop"):
        write_json(data / "stop.json", {"generation": generation, "id": identifier,
                                        "expires": int((now + 15) * 1000)})
        return
    inbox = data / "console-inbox"
    inbox.mkdir(exist_ok=True)
    write_json(inbox / (identifier + ".json"), {
        "generation": generation, "command": command, "expires": now + 15,
    })


def deliver_commands(data, generation, stream):
    for path in sorted((data / "console-inbox").glob("*.json"))[:16]:
        try:
            request = read_json(path, {})
        except ValueError:
            request = {}
        # At most once. A command left by a previous JVM cannot affect this world.
        path.unlink(missing_ok=True)
        if (not isinstance(request, dict) or request.get("generation") != generation or
                not isinstance(request.get("expires"), (int, float)) or
                request["expires"] < time.time()):
            continue
        try:
            command = normalized(request.get("command"))
        except ValueError:
            continue
        stream.write((command + "\n").encode("utf-8"))
        stream.flush()
