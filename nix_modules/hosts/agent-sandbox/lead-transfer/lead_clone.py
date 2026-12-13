#!/usr/bin/env python3
"""lead-clone: clone or update a lead repo from a seed bundle (VM, user lead).

    lead-clone --stdin [--fetch] REPO SHA256 [--into DIR]
    lead-clone --bundle FILE [--fetch] REPO SHA256 [--into DIR]

The Mac tool lead-seed pipes the bundle in with `orb run -u lead`, so it never
passes through /work. The bundle is read into a private temp file (size limit)
and refused unless its sha256 is SHA256.

Without --fetch: clone into ~/repos/REPO (default), refused if it exists, and
make it a colocated jj repo. With --fetch: fetch the bundle branches into
refs/remotes/mac/* of the existing clone, then `jj git import`.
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

REPO_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
LIMIT = 2 * 1024 * 1024 * 1024


def read_limited(src, out, limit: int) -> str:
    h = hashlib.sha256()
    total = 0
    while chunk := src.read(1 << 20):
        total += len(chunk)
        if total > limit:
            raise ValueError(f"bundle larger than {limit}")
        h.update(chunk)
        out.write(chunk)
    return h.hexdigest()


def main(argv: list[str] | None = None, stdin=None) -> int:
    ap = argparse.ArgumentParser(prog="lead-clone")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--stdin", action="store_true")
    src.add_argument("--bundle", type=Path)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("repo")
    ap.add_argument("sha256")
    ap.add_argument("--into", type=Path)
    a = ap.parse_args(argv)
    if not REPO_RE.match(a.repo) or not re.fullmatch(r"[0-9a-f]{64}", a.sha256):
        print("lead-clone: bad REPO or SHA256", file=sys.stderr)
        return 2
    target = a.into or Path.home() / "repos" / a.repo
    if a.fetch and not (target / ".git").is_dir():
        print(f"lead-clone: {target} is not a clone; run without --fetch first", file=sys.stderr)
        return 1
    if not a.fetch and (target.exists() or target.is_symlink()):
        print(f"lead-clone: {target} exists; refusing (use --fetch to update)", file=sys.stderr)
        return 1

    with tempfile.TemporaryDirectory(prefix="lead-clone-") as td:
        dst = Path(td) / "seed.bundle"
        try:
            with open(dst, "xb") as out:
                if a.stdin:
                    digest = read_limited(stdin or sys.stdin.buffer, out, LIMIT)
                else:
                    fd = os.open(str(a.bundle), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    if not stat.S_ISREG(os.fstat(fd).st_mode):
                        os.close(fd)
                        raise ValueError("bundle is not a regular file")
                    with os.fdopen(fd, "rb") as f:
                        digest = read_limited(f, out, LIMIT)
        except (OSError, ValueError) as e:
            print(f"lead-clone: {e}", file=sys.stderr)
            return 1
        if digest != a.sha256:
            print("lead-clone: sha256 does not match; refusing", file=sys.stderr)
            return 1
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        safe = ["-c", "core.hooksPath=/dev/null", "-c", "transfer.fsckObjects=true"]
        if a.fetch:
            subprocess.run(["git", "-C", str(target), *safe, "fetch", "-q", "--no-tags",
                            "--no-write-fetch-head", "--no-recurse-submodules", str(dst),
                            "+refs/heads/*:refs/remotes/mac/*"], check=True, env=env)
            subprocess.run(["jj", "-R", str(target), "git", "import"], check=True, env=env)
            print(f"fetched {a.repo} into {target} (refs/remotes/mac/*)")
            return 0
        target.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(target)], check=True, env=env)
        subprocess.run(["git", "-C", str(target), *safe, "fetch", "-q", "--no-tags",
                        "--no-write-fetch-head", "--no-recurse-submodules", str(dst),
                        "+refs/heads/*:refs/heads/*"], check=True, env=env)
        subprocess.run(["jj", "git", "init", "--colocate", str(target)], check=True, env=env)
    print(f"cloned {a.repo} into {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
