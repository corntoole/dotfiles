#!/usr/bin/env python3
"""lead-ssh-keygen: `ssh-keygen` for the VM lead, with signing done by lead-signer.

    lead-ssh-keygen -Y sign -f KEY -n NAMESPACE [-q] [FILE...]

`-Y sign` goes to the signer socket (the lead never holds the key; -f is
ignored). Without FILE: data on stdin, signature on stdout (jj). With FILE:
writes FILE.sig (lead-export). Every other operation (verify,
find-principals, check-novalidate, ...) runs the real ssh-keygen unchanged.
"""

from __future__ import annotations

import os
import socket
import sys

SOCK = os.environ.get("LEAD_SIGNER_SOCK", "/run/lead-signer/sign.sock")
SSH_KEYGEN = os.environ.get("LEAD_REAL_SSH_KEYGEN", "/run/current-system/sw/bin/ssh-keygen")


def sign(ns: str, data: bytes, sock_path: str | None = None) -> bytes:
    sock_path = sock_path or SOCK
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(60)
        s.connect(sock_path)
        s.sendall(f"{ns} {len(data)}\n".encode() + data)
        s.shutdown(socket.SHUT_WR)
        buf = bytearray()
        while chunk := s.recv(1 << 16):
            buf += chunk
    if not buf.startswith(b"OK\n"):
        raise RuntimeError(bytes(buf[:300]).decode(errors="replace").strip() or "no reply")
    return bytes(buf[3:])


def parse_sign(argv: list[str]) -> tuple[str, list[str]]:
    ns, files, i = None, [], 0
    while i < len(argv):
        a = argv[i]
        if a in ("-Y",):
            i += 2
            continue
        if a in ("-f", "-n", "-O"):
            if i + 1 >= len(argv):
                raise ValueError(f"{a} needs a value")
            if a == "-n":
                ns = argv[i + 1]
            i += 2
            continue
        if a in ("-q", "-U"):
            i += 1
            continue
        if a == "-":
            i += 1
            continue
        if a.startswith("-"):
            raise ValueError(f"unsupported option {a}")
        files.append(a)
        i += 1
    if not ns:
        raise ValueError("-n NAMESPACE is required")
    return ns, files


def is_sign(argv: list[str]) -> bool:
    return any(a == "-Y" and argv[i + 1:i + 2] == ["sign"] for i, a in enumerate(argv))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not is_sign(argv):
        os.execv(SSH_KEYGEN, [SSH_KEYGEN, *argv])
    try:
        ns, files = parse_sign(argv)
        if not files:
            sys.stdout.buffer.write(sign(ns, sys.stdin.buffer.read()))
            sys.stdout.buffer.flush()
            return 0
        for f in files:
            with open(f, "rb") as fh:
                sig = sign(ns, fh.read())
            fd = os.open(f + ".sig", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
            with os.fdopen(fd, "wb") as out:
                out.write(sig)
        return 0
    except (OSError, ValueError, RuntimeError) as e:
        print(f"lead-ssh-keygen: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
