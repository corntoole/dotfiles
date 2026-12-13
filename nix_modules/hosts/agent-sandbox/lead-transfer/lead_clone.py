#!/usr/bin/env python3
"""lead-clone: clone a seed bundle into the lead's home, checked by sha256 (VM).

    lead-clone NAME SHA256 [--into DIR]     NAME as printed by lead-seed

Copies /work/.lead-inbox/NAME.bundle (O_NOFOLLOW, regular file) to a private
temp file, refuses it unless its sha256 is SHA256, then clones it into
~/repos/REPO (default) and makes it a colocated jj repo. Refuses an existing
target.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

NAME_RE = re.compile(r"^([a-z][a-z0-9-]{0,31})-([0-9]{8}T[0-9]{6}Z)$")
LIMIT = 2 * 1024 * 1024 * 1024


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lead-clone")
    ap.add_argument("name")
    ap.add_argument("sha256")
    ap.add_argument("--inbox", type=Path, default=Path("/work/.lead-inbox"))
    ap.add_argument("--into", type=Path)
    a = ap.parse_args(argv)
    m = NAME_RE.match(a.name)
    if not m or not re.fullmatch(r"[0-9a-f]{64}", a.sha256):
        print("lead-clone: bad NAME or SHA256", file=sys.stderr)
        return 2
    target = a.into or Path.home() / "repos" / m.group(1)
    if target.exists():
        print(f"lead-clone: {target} exists; refusing", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="lead-clone-") as td:
        dst = Path(td) / "seed.bundle"
        parent = os.open(str(a.inbox.parent), os.O_RDONLY | os.O_DIRECTORY)
        try:
            dfd = os.open(a.inbox.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
        finally:
            os.close(parent)
        try:
            fd = os.open(f"{a.name}.bundle", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        finally:
            os.close(dfd)
        h = hashlib.sha256()
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > LIMIT:
                print("lead-clone: not a regular file, or too large", file=sys.stderr)
                return 1
            with os.fdopen(os.dup(fd), "rb") as src, open(dst, "xb") as out:
                while chunk := src.read(1 << 20):
                    h.update(chunk)
                    out.write(chunk)
        finally:
            os.close(fd)
        if h.hexdigest() != a.sha256:
            print("lead-clone: sha256 does not match; refusing", file=sys.stderr)
            return 1
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(target)], check=True, env=env)
        subprocess.run(["git", "-C", str(target), "-c", "transfer.fsckObjects=true", "fetch", "-q",
                        "--no-tags", "--no-write-fetch-head", str(dst), "+refs/heads/*:refs/heads/*"],
                       check=True, env=env)
        subprocess.run(["jj", "git", "init", "--colocate", str(target)], check=True, env=env)
    print(f"cloned {a.name} into {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
