#!/usr/bin/env python3
"""lead-signer: sign one request for the lead (VM, user lead-signer).

Runs per connection from the systemd socket lead-signer.socket (Accept=yes):
the connection is fd 0 and fd 1. The key (/var/lib/lead-signer/key) belongs to
user lead-signer, so the lead uid can ask for signatures but cannot read or
copy the key (plan 10.10 C5b, review C4 M1).

Request:  "NAMESPACE SIZE\\n" then SIZE bytes.
Reply:    "OK\\n" + armored signature, or "ERR reason\\n".

Rules: the peer uid (SO_PEERCRED) must be ALLOWED_UID; NAMESPACE must be in
NAMESPACES; SIZE at most MAX_SIZE. Every request is logged as one JSON line
on stderr (journald): namespace, size, sha256, peer pid/uid, and for git
commits the tree and the subject line.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import struct
import subprocess
import sys

ALLOWED_UID = 1001
NAMESPACES = {"git", "lead-bundle"}
MAX_SIZE = 4 * 1024 * 1024
KEY = os.environ.get("LEAD_SIGNER_KEY", "/var/lib/lead-signer/key")
SSH_KEYGEN = os.environ.get("LEAD_SIGNER_SSH_KEYGEN", "ssh-keygen")
TIMEOUT = 30


def log(rec: dict) -> None:
    print(json.dumps(rec, sort_keys=True), file=sys.stderr, flush=True)


def read_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(min(1 << 16, n - len(buf)))
        if not chunk:
            raise ValueError("short read")
        buf += chunk
    return bytes(buf)


def read_header(conn: socket.socket) -> bytes:
    buf = bytearray()
    while not buf.endswith(b"\n"):
        if len(buf) > 64:
            raise ValueError("header too long")
        b = conn.recv(1)
        if not b:
            raise ValueError("no header")
        buf += b
    return bytes(buf[:-1])


def commit_summary(data: bytes) -> dict:
    out = {}
    head, _, body = data.partition(b"\n\n")
    for line in head.split(b"\n"):
        if line.startswith(b"tree "):
            out["tree"] = line[5:].decode(errors="replace")[:64]
    subject = body.split(b"\n", 1)[0].decode(errors="replace")
    out["subject"] = subject[:200]
    return out


def manifest_summary(data: bytes) -> dict:
    """repo, seq and refs of a lead-bundle manifest, for the log (review C5
    m5). The manifest is lead input: only bounded, plain fields are kept."""
    try:
        m = json.loads(data)
    except ValueError:
        return {"manifest": "not JSON"}
    if not isinstance(m, dict):
        return {"manifest": "not an object"}
    out = {}
    for k in ("repo", "seq"):
        if isinstance(m.get(k), (str, int)):
            out[k] = str(m[k])[:64]
    refs = m.get("refs")
    if isinstance(refs, dict):
        out["refs"] = {str(r)[:140]: str(v)[:64] for r, v in list(refs.items())[:32]}
    return out


def handle(conn: socket.socket, peer_uid: int, peer_pid: int, key: str = KEY) -> tuple[bytes, dict]:
    rec: dict = {"event": "sign", "peer_uid": peer_uid, "peer_pid": peer_pid, "result": "refused"}
    try:
        if peer_uid != ALLOWED_UID:
            raise ValueError(f"uid {peer_uid} not allowed")
        parts = read_header(conn).decode("ascii", errors="strict").split(" ")
        if len(parts) != 2 or parts[0] not in NAMESPACES or not parts[1].isdigit():
            raise ValueError("bad header")
        ns, size = parts[0], int(parts[1])
        rec.update(namespace=ns, size=size)
        if size > MAX_SIZE:
            raise ValueError("request too large")
        data = read_exact(conn, size)
        rec["sha256"] = hashlib.sha256(data).hexdigest()
        if ns == "git":
            rec.update(commit_summary(data))
        else:
            rec.update(manifest_summary(data))
        r = subprocess.run([SSH_KEYGEN, "-q", "-Y", "sign", "-f", key, "-n", ns],
                           input=data, capture_output=True, timeout=TIMEOUT)
        if r.returncode != 0 or not r.stdout.startswith(b"-----BEGIN SSH SIGNATURE-----"):
            raise ValueError("ssh-keygen failed: " + r.stderr.decode(errors="replace")[:200])
        rec["result"] = "signed"
        return b"OK\n" + r.stdout, rec
    except (ValueError, UnicodeDecodeError, subprocess.TimeoutExpired, OSError) as e:
        rec["reason"] = str(e)
        return f"ERR {rec['reason']}\n".encode(), rec


def finish(conn: socket.socket, reply: bytes) -> None:
    """Send REPLY, then read what the client still sends (bounded), so that
    closing with unread input does not reset the connection before the
    client reads the reply."""
    try:
        conn.sendall(reply)
        conn.shutdown(socket.SHUT_WR)
        left = MAX_SIZE + 128
        while left > 0:
            chunk = conn.recv(min(1 << 16, left))
            if not chunk:
                break
            left -= len(chunk)
    except OSError:
        pass


def main() -> int:
    conn = socket.socket(fileno=0)
    conn.settimeout(TIMEOUT)
    cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _gid = struct.unpack("3i", cred)
    reply, rec = handle(conn, uid, pid)
    log(rec)
    finish(conn, reply)
    return 0 if rec["result"] == "signed" else 1


if __name__ == "__main__":
    sys.exit(main())
