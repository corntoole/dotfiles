#!/usr/bin/env python3
"""lead-export: write a signed git bundle of lead bookmarks to the outbox.

Runs as user `lead` in agent-sandbox (plan section 10, slice C2).

    lead-export REPO_NAME REPO_DIR BOOKMARK...

REPO_DIR must be below ~/repos (the lead's own clones), never /work.

Output, in OUTBOX (default ~/.lead-outbox, 0700), for sequence number N:
    REPO_NAME-N.bundle              git bundle of refs/heads/BOOKMARK...
    REPO_NAME-N.manifest.json       repo, seq, refs -> commit ids, bundle sha256
    REPO_NAME-N.manifest.json.sig   signature, namespace lead-bundle

The signature comes from the lead signer service (lead-ssh-keygen, plan 10.10
C5b); the lead uid never holds the key. The Mac side (lead-import) reads the
outbox with `orb run -u lead cat` and trusts nothing that the signature does
not cover. Files are still created through a directory fd with
O_EXCL | O_NOFOLLOW.
Each export is logged to journald (logger -t lead-export; journald adds the
real _UID).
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

NAMESPACE = "lead-bundle"
REPO_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
BOOKMARK_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
DEFAULT_OUTBOX = "~/.lead-outbox"
DEFAULT_KEY = "/var/lib/lead-signer/key.pub"
DEFAULT_SSH_KEYGEN = "lead-ssh-keygen"
DEFAULT_STATE = "~/.local/state/lead-export"
DEFAULT_REPOS_ROOT = "~/repos"


class ExportError(Exception):
    pass


def check_bookmark(name: str) -> str:
    if not BOOKMARK_RE.match(name) or ".." in name or name.endswith((".", "/", ".lock")) or "//" in name:
        raise ExportError(f"bad bookmark name: {name!r}")
    return name


def run(argv: list[str], **kw) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    return subprocess.run(argv, check=True, capture_output=True, env=env, **kw)


def git_dir_of(repo_dir: Path) -> Path:
    if (repo_dir / ".jj").is_dir():
        run(["jj", "-R", str(repo_dir), "--ignore-working-copy", "git", "export"])
        out = run(["jj", "-R", str(repo_dir), "--ignore-working-copy", "git", "root"], text=True).stdout.strip()
        return Path(out)
    if (repo_dir / ".git").is_dir():
        return repo_dir / ".git"
    raise ExportError(f"not a jj or git repo: {repo_dir}")


def next_seq(state_dir: Path, repo: str) -> int:
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    f = state_dir / f"{repo}.seq"
    try:
        cur = int(f.read_text().strip())
    except FileNotFoundError:
        cur = 0
    seq = cur + 1
    tmp = state_dir / f".{repo}.seq.tmp"
    tmp.write_text(f"{seq}\n")
    os.replace(tmp, f)
    return seq


def open_outbox(outbox: Path) -> int:
    """Return an O_NOFOLLOW directory fd for OUTBOX, creating the last part."""
    parent = os.open(str(outbox.parent), os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.mkdir(outbox.name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
        return os.open(outbox.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    finally:
        os.close(parent)


def write_new(dir_fd: int, name: str, data: bytes) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dir_fd)
    try:
        view = memoryview(data)
        while view:
            n = os.write(fd, view)
            view = view[n:]
    finally:
        os.close(fd)


def check_repo_dir(repo_dir: Path, repos_root: Path) -> Path:
    real = repo_dir.resolve(strict=True)
    root = repos_root.resolve(strict=True)
    if real == root or root not in real.parents:
        raise ExportError(f"{repo_dir} is not below {repos_root}")
    return real


def export(repo: str, repo_dir: Path, bookmarks: list[str], *, outbox: Path, key: Path,
           state_dir: Path, repos_root: Path, ssh_keygen: str = DEFAULT_SSH_KEYGEN,
           now: _dt.datetime | None = None) -> dict:
    if not REPO_NAME_RE.match(repo):
        raise ExportError(f"bad repo name: {repo!r}")
    if not bookmarks:
        raise ExportError("give at least one bookmark")
    bookmarks = [check_bookmark(b) for b in bookmarks]
    if not key.is_file():
        raise ExportError(f"signing key missing: {key}")
    repo_dir = check_repo_dir(repo_dir, repos_root)

    git_dir = git_dir_of(repo_dir)
    refs: dict[str, str] = {}
    for b in bookmarks:
        ref = f"refs/heads/{b}"
        sha = run(["git", "--git-dir", str(git_dir), "rev-parse", "--verify", f"{ref}^{{commit}}"],
                  text=True).stdout.strip()
        if not SHA_RE.match(sha):
            raise ExportError(f"unexpected commit id for {ref}: {sha!r}")
        refs[ref] = sha

    seq = next_seq(state_dir, repo)
    base = f"{repo}-{seq}"
    now = now or _dt.datetime.now(_dt.timezone.utc)
    with tempfile.TemporaryDirectory(prefix="lead-export-") as td:
        tdp = Path(td)
        bundle = tdp / "b.bundle"
        run(["git", "--git-dir", str(git_dir), "bundle", "create", str(bundle), *refs.keys()])
        bundle_bytes = bundle.read_bytes()
        manifest = {
            "version": 1,
            "repo": repo,
            "seq": seq,
            "created": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "refs": refs,
            "bundle": f"{base}.bundle",
            "bundle_sha256": hashlib.sha256(bundle_bytes).hexdigest(),
            "bundle_size": len(bundle_bytes),
        }
        mpath = tdp / "m.json"
        mbytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()
        mpath.write_bytes(mbytes)
        run([ssh_keygen, "-q", "-Y", "sign", "-f", str(key), "-n", NAMESPACE, str(mpath)])
        sig = (tdp / "m.json.sig").read_bytes()

        dfd = open_outbox(outbox)
        try:
            write_new(dfd, f"{base}.bundle", bundle_bytes)
            write_new(dfd, f"{base}.manifest.json", mbytes)
            write_new(dfd, f"{base}.manifest.json.sig", sig)
        finally:
            os.close(dfd)

    log_line = json.dumps({"event": "export", "repo": repo, "seq": seq, "refs": refs,
                           "bundle_sha256": manifest["bundle_sha256"]}, sort_keys=True)
    try:
        subprocess.run(["logger", "-t", "lead-export", "--", log_line], check=False)
    except FileNotFoundError:
        print("lead-export: logger not found; export not logged", file=sys.stderr)
    return manifest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lead-export", description=__doc__.splitlines()[0])
    ap.add_argument("repo")
    ap.add_argument("repo_dir", type=Path)
    ap.add_argument("bookmarks", nargs="+")
    ap.add_argument("--outbox", type=Path, default=Path(DEFAULT_OUTBOX))

    ap.add_argument("--key", type=Path, default=Path(DEFAULT_KEY))
    ap.add_argument("--state-dir", type=Path, default=Path(DEFAULT_STATE).expanduser())
    a = ap.parse_args(argv)
    try:
        m = export(a.repo, a.repo_dir, a.bookmarks, outbox=a.outbox.expanduser(), key=a.key,
                   state_dir=a.state_dir, repos_root=Path(DEFAULT_REPOS_ROOT).expanduser())
    except (ExportError, OSError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", b"") or b""
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
        print(f"lead-export: {e} {detail}".strip(), file=sys.stderr)
        return 1
    print(f"exported {m['repo']}-{m['seq']}: " + ", ".join(f"{r}={s[:12]}" for r, s in m["refs"].items()))
    print(f"on the Mac: lead-import {m['repo']}-{m['seq']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
