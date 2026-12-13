#!/usr/bin/python3 -I
"""lead-seed: write a bundle of a main repo's branches for the VM lead (Mac).

    lead-seed REPO           REPO is dotfiles, skills or atelier

Writes ~/agent-work/vm/.lead-inbox/REPO-<UTC time>.bundle (O_EXCL,
O_NOFOLLOW) and prints the name and its sha256. Workers can write the inbox,
so give the sha256 to the lead with the name; `lead-clone NAME SHA256` in the
VM refuses any other bytes. Logged to ~/.local/state/lead-import/import.log.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lead_import import REPOS, SHARE_ROOT, STATE_DIR, append_log, git_env  # noqa: E402

INBOX_REL = ".lead-inbox"


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0] not in REPOS:
        print(f"usage: lead-seed {{{','.join(REPOS)}}}", file=sys.stderr)
        return 2
    repo = argv[0]
    name = f"{repo}-{_dt.datetime.now(_dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    with tempfile.TemporaryDirectory(prefix="lead-seed-") as td:
        b = Path(td) / "b.bundle"
        subprocess.run(["git", "-C", str(REPOS[repo]), "-c", "core.hooksPath=/dev/null",
                        "bundle", "create", str(b), "--branches"],
                       check=True, capture_output=True, env=git_env())
        data = b.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    root = os.open(str(SHARE_ROOT), os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.mkdir(INBOX_REL, 0o755, dir_fd=root)
        except FileExistsError:
            pass
        dfd = os.open(INBOX_REL, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root)
    finally:
        os.close(root)
    try:
        fd = os.open(f"{name}.bundle", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644,
                     dir_fd=dfd)
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
        finally:
            os.close(fd)
    finally:
        os.close(dfd)
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    append_log(STATE_DIR, {"event": "seed", "name": name, "repo": repo, "bundle_sha256": digest,
                           "time": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    print(json.dumps({"name": name, "sha256": digest}))
    print(f"in the VM, as lead: lead-clone {name} {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
