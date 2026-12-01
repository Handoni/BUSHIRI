"""Send a magic packet for a still-pending Discord start request."""
import argparse
import ipaddress
import re
import socket
import time
from common import poll, report, settings


def magic_packet(mac):
    if not re.fullmatch(r"(?:[a-fA-F0-9]{2}[:-]){5}[a-fA-F0-9]{2}|[a-fA-F0-9]{12}", mac):
        raise ValueError("Invalid Ethernet MAC")
    return b"\xff" * 6 + bytes.fromhex(mac.replace(":", "").replace("-", "")) * 16


def send(config):
    packet = magic_packet(config["mac"])
    address = socket.gethostbyname(config["destination"])
    port = int(config.get("port", 9))
    if not 1 <= port <= 65535:
        raise ValueError("Invalid wake port")
    if config.get("wan") and not ipaddress.ip_address(address).is_global:
        raise ValueError("WAN mode needs a public IPv4 destination")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):
            udp.sendto(packet, (address, port))
            time.sleep(0.2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    args = ap.parse_args()
    config = settings(args.config)
    last_id, last_sent = None, 0.0

    def tick():
        nonlocal last_id, last_sent
        wanted = report(config, "relay", {}).get("wake")
        if wanted and (wanted != last_id or time.monotonic() - last_sent >= 30):
            send(config)
            last_id, last_sent = wanted, time.monotonic()

    poll(tick)


if __name__ == "__main__":
    main()
