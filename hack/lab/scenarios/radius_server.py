"""Disposable RFC 2865 fixture for two generated, single-block PAP test identities."""

import hashlib
import hmac
from pathlib import Path
import socket
import struct


def digest(data):
    # RFC 2865 sections 3 and 5.2 require MD5 for interoperable packets.
    return hashlib.md5(data, usedforsecurity=False).digest()


def response(packet, key, users):
    if len(packet) < 20 or packet[0] != 1 or int.from_bytes(packet[2:4], "big") != len(packet):
        return None
    attrs = {}
    offset = 20
    while offset < len(packet):
        if offset + 2 > len(packet):
            return None
        kind, size = packet[offset:offset+2]
        if size < 2 or offset + size > len(packet) or kind in attrs:
            return None
        attrs[kind] = packet[offset+2:offset+size]
        offset += size
    auth = packet[4:20]
    password = users.get(attrs.get(1))
    accepted = False
    if password and attrs.get(32) in (b"radar-root", b"radar-vega") and attrs.get(5) == struct.pack("!I", 10):
        expected = bytes(x ^ y for x, y in zip(password.ljust(16, b"\0"), digest(key + auth), strict=True))
        accepted = hmac.compare_digest(attrs.get(2, b""), expected)
    header = struct.pack("!BBH", 2 if accepted else 3, packet[1], 20)
    return header + digest(header + auth + key)


if __name__ == "__main__":
    files = Path("/inputs")
    shared = (files / "shared").read_bytes()
    directory = {name.encode(): (files / name).read_bytes() for name in ("pilot-root", "pilot-vega")}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("0.0.0.0", 1812))
        while True:
            request, peer = server.recvfrom(4096)
            answer = response(request, shared, directory)
            if answer:
                server.sendto(answer, peer)
