#!/usr/bin/python3 -I
"""lead-seed: give named branches of a main repo to the VM lead (Mac).

    lead-seed [--fetch] REPO BRANCH...     REPO is dotfiles, skills or atelier

Makes a git bundle of refs/heads/BRANCH... only (not all branches), and pipes
it straight into the lead's home with
    orb run -m agent-sandbox -u lead lead-clone --stdin [--fetch] REPO SHA256
Nothing goes through /work, so workers never see or swap the bundle. Without
--fetch, lead-clone makes ~/repos/REPO (refused if it exists). With --fetch, it
fetches the branches into refs/remotes/mac/* of the existing clone.
Each seed is logged to ~/.local/state/lead-import/import.log.

    --out FILE   write the bundle to FILE instead (tests, or a manual copy)
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent))
from lead_import import REPOS, STATE_DIR, VM_MACHINE, OrbSource, append_log, clean, git_env  # noqa: E402

BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
VM_LEAD_CLONE = "/run/current-system/sw/bin/lead-clone"


def bundle(repo_path: Path, branches: list[str], out: Path) -> None:
    env = git_env()
    refs = []
    for b in branches:
        if not BRANCH_RE.match(b) or ".." in b or b.endswith((".lock", "/", ".")):
            raise SystemExit(f"lead-seed: bad branch name {b!r}")
        ref = f"refs/heads/{b}"
        r = subprocess.run(["git", "-C", str(repo_path), "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"],
                           capture_output=True, text=True, env=env)
        if r.returncode != 0:
            raise SystemExit(f"lead-seed: no branch {b} in {repo_path} (run jj git export first?)")
        refs.append(ref)
    subprocess.run(["git", "-C", str(repo_path), "-c", "core.hooksPath=/dev/null",
                    "bundle", "create", str(out), *refs],
                   check=True, capture_output=True, env=env)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lead-seed", description=__doc__.splitlines()[0])
    ap.add_argument("--fetch", action="store_true", help="update an existing clone")
    ap.add_argument("--out", type=Path, help="write the bundle here, do not run orb")
    ap.add_argument("repo", choices=sorted(REPOS))
    ap.add_argument("branches", nargs="+")
    a = ap.parse_args(argv)
    name = f"{a.repo}-{_dt.datetime.now(_dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    with tempfile.TemporaryDirectory(prefix="lead-seed-") as td:
        b = Path(td) / "b.bundle"
        bundle(REPOS[a.repo], a.branches, b)
        data = b.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    record = {"event": "seed", "name": name, "repo": a.repo, "branches": a.branches,
              "fetch": a.fetch, "bundle_sha256": digest,
              "time": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    if a.out:
        fd = os.open(str(a.out), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        record["target"] = f"file:{a.out}"
        rc = 0
    else:
        orb = OrbSource().orb
        if not orb:
            print("lead-seed: orb not found", file=sys.stderr)
            return 2
        argv2 = [orb, "run", "-m", VM_MACHINE, "-u", "lead", VM_LEAD_CLONE, "--stdin"]
        if a.fetch:
            argv2.append("--fetch")
        argv2 += [a.repo, digest]
        # VM output goes to the Mac terminal only after clean() (review C5 m2).
        r = subprocess.run(argv2, input=data, capture_output=True)
        rc = r.returncode
        for stream, text in ((sys.stdout, r.stdout), (sys.stderr, r.stderr)):
            if text:
                stream.write(clean(text[-65536:].decode(errors="replace")))
                if not text.endswith(b"\n"):
                    stream.write("\n")
        record["target"] = f"orb:{VM_MACHINE}"
        record["result"] = "ok" if rc == 0 else f"lead-clone exit {rc}"
    STATE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    append_log(STATE_DIR, record)
    print(json.dumps({"name": name, "sha256": digest, "exit": rc}))
    return rc


if __name__ == "__main__":
    sys.exit(main())
