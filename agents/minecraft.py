"""Minecraft Java status ping (read-only) with bounded packet parsing."""
import json
import socket


def integer(n):
    data = bytearray()
    while n > 127:
        data.append((n & 127) | 128)
        n >>= 7
    data.append(n)
    return bytes(data)


def read_integer(stream):
    value = 0
    for shift in range(0, 35, 7):
        b = stream.read(1)
        if not b:
            raise ValueError("Short status packet")
        value |= (b[0] & 127) << shift
        if not b[0] & 128:
            return value
    raise ValueError("Invalid status length")


def players(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as conn:
            handshake = b"\x00" + integer(767) + b"\x09localhost" + port.to_bytes(2, "big") + b"\x01"
            conn.sendall(integer(len(handshake)) + handshake + b"\x01\x00")
            with conn.makefile("rb") as stream:
                total = read_integer(stream)
                if not 3 <= total <= 1048576 or read_integer(stream) != 0:
                    return None
                length = read_integer(stream)
                if not 0 < length < total:
                    return None
                body = stream.read(length)
                if len(body) != length:
                    return None
                count = json.loads(body)["players"]["online"]
                return count if type(count) is int and count >= 0 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None
