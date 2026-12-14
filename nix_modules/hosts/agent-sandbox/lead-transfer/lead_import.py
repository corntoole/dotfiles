#!/usr/bin/python3 -I
"""lead-import: fetch a signed lead bundle into refs/remotes/lead/* (Mac).

    lead-import [--dry-run] NAME          NAME is REPO-SEQ, e.g. dotfiles-3

Reads NAME.bundle, NAME.manifest.json and NAME.manifest.json.sig from the
lead's outbox in the VM, /home/lead/.lead-outbox (0700, not on /work), with
`orb run -m agent-sandbox -u lead cat`. Workers cannot write there, but a
steered lead can, so nothing there is trusted until checked:

1. Copy the three files into a private temp dir (size limits, timeout).
2. ssh-keygen -Y verify the manifest: allowed signers file, identity
   lead@agent-sandbox, namespace lead-bundle.
3. The manifest repo maps to a fixed main repo (REPOS below, not from the
   manifest). seq must be higher than the last imported seq for that repo.
   The bundle copy must match bundle_sha256.
4. git bundle verify, then fetch the manifest refs only into
   refs/lead-incoming/*, with fsck. Tips must equal the manifest ids.
5. Every new commit (not reachable from any other ref) must have a good
   SSH signature from the same allowed signers file (%G? == G).
6. Then move the refs to refs/remotes/lead/* in one atomic transaction
   (jj shows NAME@lead). On any failure, delete refs/lead-incoming/* and
   refuse.
7. Print the touched paths that match SENSITIVE (config that Mac processes
   run or trust). Review lead commits only in a separate jj workspace that no
   home-manager link points to, never in the main checkout.

Every run (accepted or refused) appends one JSON line to
~/.local/state/lead-import/import.log and sends it to `logger -t lead-import`.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import fnmatch
import hashlib
import json
import os
import posixpath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unicodedata
from collections.abc import Iterable, Iterator
from pathlib import Path

HOME = Path.home()
REPOS = {
    "dotfiles": HOME / "Projects/Git/dotfiles",
    "skills": HOME / "Projects/personal/corntoole/skills",
    "atelier": HOME / "Projects/personal/corntoole/atelier",
}
VM_MACHINE = "agent-sandbox"
VM_OUTBOX = "/home/lead/.lead-outbox"
VM_CAT = "/run/current-system/sw/bin/cat"
ORB_CANDIDATES = ("/usr/local/bin/orb", "/opt/homebrew/bin/orb", str(HOME / ".orbstack/bin/orb"))
FETCH_TIMEOUT = 600
ALLOWED_SIGNERS = HOME / ".config/lead-import/allowed_signers"
STATE_DIR = HOME / ".local/state/lead-import"
IDENTITY = "lead@agent-sandbox"
NAMESPACE = "lead-bundle"
NAME_RE = re.compile(r"^([a-z][a-z0-9-]{0,31})-([1-9][0-9]{0,8})$")
REF_RE = re.compile(r"^refs/heads/[A-Za-z0-9][A-Za-z0-9._/-]{0,127}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}([0-9a-f]{24})?$")
LIMITS = {"manifest": 64 * 1024, "sig": 16 * 1024, "bundle": 1024 * 1024 * 1024}
SSH_KEYGEN = "/usr/bin/ssh-keygen"
# The signer key (VM /var/lib/lead-signer/key.pub). A manifest signed by any
# other key in allowed_signers is refused (review C5 m8). After a key change,
# update this pin from a reviewed commit.
PINNED_KEY = "SHA256:FCkTj0fnE/3lxLcJShK/ZDJaF7lYRRGTPvPP7Hlft6Y"
LOGGER = "/usr/bin/logger"
MAX_TREE_ENTRIES = 20_000
MAX_TIP_LINKS = 1_000
MAX_LINK_BYTES = 4_096
MAX_LINK_STEPS = 8

# Paths that a Mac process runs or trusts. A match is a warning, not a refusal.
# Each pattern matches at the top and below any folder ("*/" is added). The
# match is on the case-folded, Unicode-normalized path, because APFS ignores
# case and normalization: .Claude/ and CLAUDE.MD load on the Mac as .claude/
# and CLAUDE.md (review C8 M3). Keep in step with vm_workspace.py SENSITIVE
# (skills rex-team); a test checks the two sets are equal.
# Every symlink (mode 120000) and gitlink (160000) in the touched paths is also
# listed, whatever its name, as "PATH -> TARGET" (blob text, or "gitlink"),
# because a link can make a neutral folder act as .claude (review C9 M2).
# Changes under links or their targets in incoming tips are also flagged,
# including when the links themselves are unchanged (review C10 M2).
SENSITIVE = (
    # Agent instructions, settings, skills, MCP.
    ".claude/*", ".mcp.json", "claude.md", "claude.local.md", "agents.md", "skill.md",
    "gemini.md", ".agents/*", ".pi/*", ".codex/*", ".gemini/*", ".cursor/*",
    ".cursorrules", ".windsurf/*", "rex-team/*", "lead-transfer/*",
    # Shell, env and tool managers that run code on cd or on open.
    ".envrc", ".direnv/*", ".env", ".env.*", "mise.toml", ".mise.toml",
    "mise.local.toml", ".mise.local.toml", ".mise/*", ".tool-versions",
    # Editors.
    ".nvim.lua", ".lazy.lua", ".exrc", ".nvimrc", ".vimrc", ".vscode/*", ".zed/*",
    ".idea/*", ".helix/*", ".devcontainer/*",
    # Git, hooks, CI.
    ".gitattributes", ".gitmodules", "hooks/*", ".husky/*", ".github/*",
    ".pre-commit-config.yaml",
    # Build and package files that run code.
    "*.nix", "flake.lock", "bin/*", "*.sh", "dot_config/*", "makefile", "justfile",
    "package.json", ".npmrc", ".yarnrc", ".yarnrc.yml", ".cargo/*",
    "nix_modules/*", "*.code-workspace", "conftest.py", "pyproject.toml", "setup.py",
    "build.rs", "cargo.toml", "bunfig.toml", ".yarn/*", ".pnpmfile.cjs", "lefthook.yml",
    ".config/mise.toml", "eslint.config.*",
    "tox.ini", "noxfile.py", "setup.cfg", "vite.config.*", "vitest.config.*", "jest.config.*",
    "webpack.config.*", "playwright.config.*", "rakefile", "gemfile", ".python-version", ".nvmrc",
)
_SENSITIVE_PATTERNS = tuple(sorted({q for p in SENSITIVE for q in (p, "*/" + p)}))


def _path_forms(path: str) -> set[str]:
    forms = set()
    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        folded = unicodedata.normalize(form, path).casefold()
        forms.update((folded, unicodedata.normalize(form, folded)))
    return forms


def is_sensitive(path: str) -> bool:
    # "path/_" lets "dir/*" match a path that ends at the component "dir".
    return any(fnmatch.fnmatchcase(form, pat)
               for probe in (path, path + "/_")
               for form in _path_forms(probe) for pat in _SENSITIVE_PATTERNS)


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(text: str) -> str:
    """Text from the VM, made safe for the Mac terminal: no ESC, no OSC 52 or
    OSC 8, no C1 controls (review C5 m2). Newlines and tabs stay."""
    return _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)


def one_line(text: str) -> str:
    """clean() plus newline, carriage return and tab escaped: one output line."""
    # Keep undecodable Git names distinct internally, but printable here.
    text = text.encode("utf-8", errors="backslashreplace").decode("utf-8")
    return (clean(text).replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


class Refused(Exception):
    pass


def git_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git(repo: Path, *args: str, allowed: Path, check: bool = True,
        text: bool = True, nul_limit: int | None = None) -> subprocess.CompletedProcess:
    argv = ["git", "-C", str(repo),
            "-c", "core.hooksPath=/dev/null",
            "-c", "transfer.fsckObjects=true",
            "-c", "fetch.fsckObjects=true",
            "-c", f"gpg.ssh.allowedSignersFile={allowed}",
            *args]
    if nul_limit is None:
        return subprocess.run(argv, capture_output=True, text=text, env=git_env(), check=check)
    if text:
        raise ValueError("bounded NUL-delimited Git listings must be binary")
    # Bound NUL-delimited listings while Git is still writing them, rather
    # than capturing an arbitrarily large tree before counting its entries.
    with tempfile.TemporaryFile() as err, subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=err, env=git_env()) as p:
        out = bytearray()
        count = 0
        try:
            while chunk := p.stdout.read1(65536):
                count += chunk.count(b"\0")
                if count > nul_limit:
                    raise Refused(f"git {args[0]} exceeds the limit of {nul_limit} tree entries per tip")
                out.extend(chunk)
        except BaseException:
            p.kill()
            raise
        status = p.wait()
        err.seek(0)
        result = subprocess.CompletedProcess(argv, status, bytes(out), err.read())
        if check:
            result.check_returncode()
        return result


def open_dir_nofollow(root: Path, rel: str) -> int:
    fd = os.open(str(root), os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in Path(rel).parts:
            nfd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nfd
        return fd
    except BaseException:
        os.close(fd)
        raise


class OrbSource:
    """The outbox in the VM lead's home, read with `orb run -u lead cat`."""

    def __init__(self, orb: str | None = None, machine: str = VM_MACHINE, outbox: str = VM_OUTBOX):
        self.orb = orb or shutil.which("orb") or next((c for c in ORB_CANDIDATES if os.path.exists(c)), None)
        self.machine, self.outbox = machine, outbox

    def label(self) -> str:
        return f"orb:{self.machine}:{self.outbox}"

    def fetch(self, name: str, dest: Path, limit: int) -> None:
        if not self.orb:
            raise Refused("orb not found")
        argv = [self.orb, "run", "-m", self.machine, "-u", "lead", VM_CAT, "--", f"{self.outbox}/{name}"]
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        timer = threading.Timer(FETCH_TIMEOUT, p.kill)
        timer.start()
        try:
            copied = 0
            with open(dest, "xb") as out:
                while chunk := p.stdout.read(1 << 20):
                    copied += len(chunk)
                    if copied > limit:
                        p.kill()
                        raise Refused(f"{name} larger than {limit}")
                    out.write(chunk)
            err = clean(p.stderr.read(4096).decode(errors="replace").strip())
            if p.wait() != 0:
                raise Refused(f"cannot read {name} in the VM: {err[:200]}")
        finally:
            timer.cancel()
            if p.poll() is None:
                p.kill()
            p.wait()


class DirSource:
    """A local directory (tests). O_NOFOLLOW on every part below ROOT."""

    def __init__(self, root: Path, rel: str):
        self.root, self.rel = root, rel

    def label(self) -> str:
        return f"dir:{self.root}/{self.rel}"

    def fetch(self, name: str, dest: Path, limit: int) -> None:
        try:
            dfd = open_dir_nofollow(self.root, self.rel)
        except OSError as e:
            raise Refused(f"cannot open outbox: {e.strerror}")
        try:
            copy_in(dfd, name, dest, limit)
        finally:
            os.close(dfd)


def copy_in(dir_fd: int, name: str, dest: Path, limit: int) -> None:
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    except FileNotFoundError:
        raise Refused(f"missing {name}")
    except OSError as e:
        raise Refused(f"cannot open {name}: {e.strerror}")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise Refused(f"{name} is not a regular file")
        if st.st_size > limit:
            raise Refused(f"{name} too large ({st.st_size} > {limit})")
        with os.fdopen(os.dup(fd), "rb") as src, open(dest, "xb") as out:
            copied = 0
            while chunk := src.read(1 << 20):
                copied += len(chunk)
                if copied > limit:
                    raise Refused(f"{name} grew past {limit}")
                out.write(chunk)
    finally:
        os.close(fd)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def verify_manifest(mpath: Path, spath: Path, allowed: Path) -> str:
    with open(mpath, "rb") as f:
        r = subprocess.run([SSH_KEYGEN, "-Y", "verify", "-f", str(allowed), "-I", IDENTITY,
                            "-n", NAMESPACE, "-s", str(spath)],
                           stdin=f, capture_output=True, text=True)
    if r.returncode != 0:
        raise Refused(f"bad manifest signature: {(r.stderr or r.stdout).strip()[:300]}")
    m = re.search(r"key (SHA256:[A-Za-z0-9+/=]+)", r.stdout + r.stderr)
    return m.group(1) if m else "unknown"


def load_state(state_dir: Path) -> dict:
    try:
        return json.loads((state_dir / "state.json").read_text())
    except FileNotFoundError:
        return {}


def save_state(state_dir: Path, state: dict) -> None:
    tmp = state_dir / ".state.json.tmp"
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, state_dir / "state.json")


def append_log(state_dir: Path, record: dict) -> None:
    line = json.dumps(record, sort_keys=True)
    fd = os.open(str(state_dir / "import.log"),
                 os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, (line + "\n").encode())
    finally:
        os.close(fd)
    if os.path.exists(LOGGER):
        subprocess.run([LOGGER, "-t", "lead-import", "--", line[:900]], check=False)


def check_manifest(m: object, name: str, repo_name: str, seq: int) -> dict:
    if not isinstance(m, dict) or m.get("version") != 1:
        raise Refused("manifest version is not 1")
    if m.get("repo") != repo_name or m.get("seq") != seq:
        raise Refused(f"manifest names {m.get('repo')}-{m.get('seq')}, not {name}")
    if m.get("bundle") != f"{name}.bundle":
        raise Refused("manifest bundle name does not match")
    refs = m.get("refs")
    if not isinstance(refs, dict) or not refs or len(refs) > 64:
        raise Refused("manifest refs missing or too many")
    for ref, sha in refs.items():
        if not isinstance(ref, str) or not REF_RE.match(ref) or ".." in ref or ref.endswith((".lock", "/", ".")):
            raise Refused(f"bad ref name {ref!r}")
        if not isinstance(sha, str) or not SHA_RE.match(sha):
            raise Refused(f"bad commit id for {ref}")
    if not isinstance(m.get("bundle_sha256"), str) or not re.match(r"^[0-9a-f]{64}$", m["bundle_sha256"]):
        raise Refused("bad bundle_sha256")
    return refs


def _target(path: str, text: str) -> str | None:
    """Resolve a link lexically: empty string for repo root, None for no target."""
    if not text or "\0" in text or posixpath.isabs(text):
        return None
    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), text))
    if target == ".." or target.startswith("../"):
        return None
    return "" if target == "." else target


def _parents(path: str) -> Iterator[str]:
    while path:
        path = path.rpartition("/")[0]
        yield path


def _tip_links(repo_path: Path, tips: Iterable[str], allowed: Path) -> Iterator[dict[str, str]]:
    count = 0
    for tip in sorted(set(tips)):
        out = git(repo_path, "ls-tree", "-r", "-z", "--full-tree", tip, allowed=allowed,
                  text=False, nul_limit=MAX_TREE_ENTRIES).stdout
        links = {}
        for entry in out.split(b"\0")[:-1]:
            meta, path = entry.split(b"\t", 1)
            mode, _, oid = meta.split()
            if mode == b"120000":
                count += 1
                if count > MAX_TIP_LINKS:
                    raise Refused(f"incoming tip trees exceed the limit of {MAX_TIP_LINKS} symlinks")
                links[os.fsdecode(path)] = oid.decode("ascii")
        yield links


def sensitive_paths(repo_path: Path, commits: list[str], allowed: Path, *,
                    tips: Iterable[str]) -> tuple[int, list[str]]:
    blobs: dict[str, str] = {}

    def link_text(oid: str) -> str:
        if oid not in blobs:
            size = git(repo_path, "cat-file", "-s", oid, allowed=allowed).stdout
            if int(size) > MAX_LINK_BYTES:
                raise Refused(f"symlink blob {oid} exceeds the limit of {MAX_LINK_BYTES} bytes")
            blob = git(repo_path, "cat-file", "blob", oid, allowed=allowed, text=False).stdout
            blobs[oid] = os.fsdecode(blob)
        return blobs[oid]

    paths: set[str] = set()
    changed_links: dict[str, str] = {}
    if commits:
        # -z preserves literal names; --raw gives the new mode and blob id.
        out = git(repo_path, "show", "-z", "--no-renames", "--raw", "--no-abbrev",
                  "--format=", "-m", *commits, allowed=allowed, text=False).stdout
        tokens = iter(out.split(b"\0"))
        for meta, raw_path in zip(tokens, tokens):
            _, mode, _, oid, _ = meta.split()
            path = os.fsdecode(raw_path)
            paths.add(path)
            if mode == b"160000":
                changed_links[path] = "gitlink"
            elif mode == b"120000":
                changed_links[path] = link_text(oid.decode("ascii"))

    below_link: dict[str, str] = {}
    at_target: dict[str, str] = {}
    deep: dict[str, str] = {}
    for links in _tip_links(repo_path, tips, allowed):
        for path, oid in links.items():
            text = link_text(oid)
            label = f"{one_line(path)} -> {one_line(text)}"
            below_link.setdefault(path, label)
            target = _target(path, text)
            for step in range(1, MAX_LINK_STEPS + 1):
                if target is None:
                    break
                at_target.setdefault(target, label)
                # Follow the first symlink prefix, keeping the remaining path.
                parts = [target, *_parents(target)]
                prefix = next((p for p in reversed(parts) if p in links), None)
                if prefix is None:
                    break
                if step == MAX_LINK_STEPS:
                    # Warn on the link itself even if it was not changed.
                    deep.setdefault(path, label)
                    break
                dest = _target(prefix, link_text(links[prefix]))
                suffix = target[len(prefix):].lstrip("/")
                target = posixpath.join(dest, suffix) if dest is not None and suffix else dest

    hits = {p: f"{one_line(p)} -> {one_line(t)}" for p, t in changed_links.items()}
    for path in paths - hits.keys():
        label = at_target.get(path)
        if label is None:
            for parent in _parents(path):
                label = below_link.get(parent) or at_target.get(parent)
                if label is not None:
                    break
        if label is not None:
            hits[path] = f"{one_line(path)} (below link {label})"
        elif is_sensitive(path):
            hits[path] = one_line(path)
    for path, label in deep.items():
        hits[path] = f"{hits.get(path, label)} (link chain exceeds {MAX_LINK_STEPS} steps)"
    return len(paths), sorted(hits.values())


def move_refs(repo_path: Path, refs: dict, allowed: Path) -> None:
    lines = ["start"]
    for ref, sha in refs.items():
        lines.append(f"update refs/remotes/lead/{ref[len('refs/heads/'):]} {sha}")
    lines += ["prepare", "commit"]
    argv = ["git", "-C", str(repo_path), "-c", "core.hooksPath=/dev/null", "update-ref", "--stdin"]
    r = subprocess.run(argv, input="\n".join(lines) + "\n", capture_output=True, text=True, env=git_env())
    if r.returncode != 0:
        raise Refused(f"ref update failed, no ref moved: {r.stderr.strip()[:300]}")


def import_bundle(name: str, *, repos: dict, source, allowed: Path,
                  state_dir: Path, dry_run: bool = False, pinned_key: str | None = None) -> dict:
    record: dict = {"time": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "name": name, "result": "refused", "source": source.label()}
    state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    repo_path = None
    incoming: list[str] = []
    try:
        mm = NAME_RE.match(name)
        if not mm:
            raise Refused("NAME must be REPO-SEQ")
        repo_name, seq = mm.group(1), int(mm.group(2))
        record.update(repo=repo_name, seq=seq)
        if repo_name not in repos:
            raise Refused(f"unknown repo {repo_name!r}")
        repo_path = repos[repo_name]
        if not allowed.is_file():
            raise Refused(f"allowed signers file missing: {allowed}")

        with tempfile.TemporaryDirectory(prefix="lead-import-") as td:
            tdp = Path(td)
            os.chmod(tdp, 0o700)
            mpath, spath, bpath = tdp / "m.json", tdp / "m.json.sig", tdp / "b.bundle"
            source.fetch(f"{name}.manifest.json", mpath, LIMITS["manifest"])
            source.fetch(f"{name}.manifest.json.sig", spath, LIMITS["sig"])
            source.fetch(f"{name}.bundle", bpath, LIMITS["bundle"])

            record["key"] = verify_manifest(mpath, spath, allowed)
            if pinned_key and record["key"] != pinned_key:
                raise Refused(f"manifest key {record['key']} is not the pinned signer key")
            try:
                manifest = json.loads(mpath.read_text())
            except ValueError:
                raise Refused("manifest is not JSON")
            refs = check_manifest(manifest, name, repo_name, seq)
            record["refs"] = refs
            last = load_state(state_dir).get(repo_name, 0)
            if seq <= last:
                raise Refused(f"seq {seq} is not newer than last import {last}")
            digest = sha256(bpath)
            record["bundle_sha256"] = digest
            if digest != manifest["bundle_sha256"]:
                raise Refused("bundle sha256 does not match the signed manifest")

            r = git(repo_path, "bundle", "verify", str(bpath), allowed=allowed, check=False)
            if r.returncode != 0:
                raise Refused(f"git bundle verify failed: {r.stderr.strip()[:300]}")

            refspecs = []
            for ref in refs:
                short = ref[len("refs/heads/"):]
                incoming.append(f"refs/lead-incoming/{short}")
                refspecs.append(f"+{ref}:refs/lead-incoming/{short}")
            r = git(repo_path, "fetch", "--no-tags", "--no-write-fetch-head", "--no-recurse-submodules",
                    str(bpath), *refspecs, allowed=allowed, check=False)
            if r.returncode != 0:
                raise Refused(f"git fetch failed: {r.stderr.strip()[:300]}")
            for ref, sha in refs.items():
                got = git(repo_path, "rev-parse", "--verify",
                          f"refs/lead-incoming/{ref[len('refs/heads/'):]}^{{commit}}",
                          allowed=allowed).stdout.strip()
                if got != sha:
                    raise Refused(f"{ref} tip {got[:12]} is not the signed {sha[:12]}")

            new = git(repo_path, "rev-list", *incoming, "--not", "--exclude=refs/lead-incoming/*",
                      "--all", allowed=allowed).stdout.split()
            record["new_commits"] = len(new)
            bad = []
            for c in new:
                st = git(repo_path, "log", "-1", "--format=%G?", c, allowed=allowed).stdout.strip()
                if st != "G":
                    bad.append(f"{c[:12]}={st or '?'}")
            if bad:
                raise Refused("commits without a good lead signature: " + ", ".join(bad[:10]))
            record["paths"], record["sensitive"] = sensitive_paths(
                repo_path, new, allowed, tips=refs.values())

            if dry_run:
                record["result"] = "dry-run ok"
            else:
                move_refs(repo_path, refs, allowed)
                state = load_state(state_dir)
                state[repo_name] = seq
                save_state(state_dir, state)
                record["result"] = "accepted"
    except Refused as e:
        record["reason"] = str(e)
    finally:
        if repo_path is not None:
            for ref in incoming:
                git(repo_path, "update-ref", "-d", ref, allowed=allowed, check=False)
        append_log(state_dir, record)
    return record


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="lead-import", description=__doc__.splitlines()[0])
    ap.add_argument("name", help="REPO-SEQ, as printed by lead-export")
    ap.add_argument("--dry-run", action="store_true", help="check everything, move no refs")
    a = ap.parse_args(argv)
    if shutil.which("git") is None:
        print("lead-import: git not found", file=sys.stderr)
        return 2
    rec = import_bundle(a.name, repos=REPOS, source=OrbSource(),
                        allowed=ALLOWED_SIGNERS, state_dir=STATE_DIR, dry_run=a.dry_run,
                        pinned_key=PINNED_KEY)
    if rec["result"] == "refused":
        print(f"lead-import: REFUSED {clean(a.name)}: {clean(str(rec.get('reason')))}", file=sys.stderr)
        return 1
    print(f"lead-import: {rec['result']} {a.name} key={rec.get('key')} new_commits={rec.get('new_commits')}")
    for ref, sha in rec.get("refs", {}).items():
        print(f"  {ref[len('refs/heads/'):]}@lead = {sha[:12]}")
    hits = rec.get("sensitive") or []
    print(f"  {rec.get('paths', 0)} paths changed, {len(hits)} sensitive")
    for p in hits[:50]:
        print(f"  SENSITIVE {clean(p)}")
    if hits:
        print("  Review in a separate jj workspace (jj workspace add --no-colocate), not in the main checkout.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
