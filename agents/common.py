"""Small outbound HTTPS client shared by the Windows host and Android relay."""
import json
import os
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit


def settings(path):
    config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    target = urlsplit(config["url"])
    if target.scheme != "https" or not target.hostname or target.username or target.password or target.query or target.fragment:
        raise ValueError("url must be an HTTPS origin")
    if len(config.get("token", "")) < 32:
        raise ValueError("agent token must be at least 32 characters")
    return config


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def report(config, kind, data):
    url = config["url"].rstrip("/") + "/api/agent/" + kind
    if os.name == "nt":
        # Schannel uses the same Windows system trust store as the dashboard client.
        # Pass the credential over stdin instead of the process command line.
        curl = Path(os.environ["SystemRoot"]) / "System32" / "curl.exe"
        result = subprocess.run(
            [str(curl), "-q", "--proto", "=https", "--max-time", "8", "--silent",
             "--show-error", "--fail", "--header", "@-", "--header", "Content-Type: application/json",
             "--user-agent", "BUSHIRI-ATM10/1", "--data-binary", json.dumps(data), url],
            input=("Authorization: Bearer " + config["token"] + "\n").encode(),
            capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise OSError("HTTPS report failed (curl " + str(result.returncode) + ")")
        return json.loads(result.stdout)
    req = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Authorization": "Bearer " + config["token"], "Content-Type": "application/json",
                 "User-Agent": "BUSHIRI-ATM10/1"})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=8) as response:
        return json.load(response)


def poll(step, interval=10, wait=time.sleep):
    while True:
        try:
            step()
        except (OSError, ValueError, RuntimeError) as exc:
            print(time.strftime("%Y-%m-%d %H:%M:%S"), str(exc), flush=True)
        wait(interval)


def write_json(path, value):
    temp = path.with_name(path.name + "." + str(os.getpid()) + ".tmp")
    temp.write_text(json.dumps(value), encoding="utf-8")
    os.replace(temp, path)


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
