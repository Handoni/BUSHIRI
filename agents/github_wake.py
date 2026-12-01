"""One-shot GitHub-hosted sender, authenticated to the Worker using GitHub OIDC."""
import json
import os
import re
import sys
import urllib.request
from urllib.parse import urlencode
from common import NoRedirect
from wake import send


def main():
    request_id = sys.argv[1]
    if not re.fullmatch(r"\d{15,22}", request_id):
        raise ValueError("Invalid request ID")
    opener = urllib.request.build_opener(NoRedirect())
    oidc_url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
    oidc_url += ("&" if "?" in oidc_url else "?") + urlencode({"audience": "bushiri-atm10-wake"})
    auth = {"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]}
    with opener.open(urllib.request.Request(oidc_url, headers=auth), timeout=8) as r:
        token = json.load(r)["value"]
    request = urllib.request.Request(
        "https://bushiri-api.sang1234yun.workers.dev/api/agent/wan-target",
        data=json.dumps({"id": request_id}).encode(),
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                 "User-Agent": "BUSHIRI-ATM10-WoL/1"})
    with opener.open(request, timeout=8) as r:
        destination = json.load(r)
    if destination.get("send"):
        send(dict(destination, wan=True))
        print("Sent 3 UDP magic packets. Delivery requires separate receiver confirmation.")
    else:
        print("Request expired, superseded, or the host is already online.")


if __name__ == "__main__":
    main()
