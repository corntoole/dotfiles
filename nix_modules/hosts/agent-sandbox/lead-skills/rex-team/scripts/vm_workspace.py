#!/usr/bin/env python3
"""Export a lead checkout into the VM host root and collect a patch back.

export --src LEAD_DIR --name NAME
    Copy the VCS-tracked files of LEAD_DIR ("jj file list" run in LEAD_DIR) to
    <host root>/NAME. Untracked and ignored files (.env, node_modules) are never
    copied. Refuses an existing NAME and any tracked special file; tracked symlinks
    are not copied and are listed as "skipped".
    Tracked names outside the strict name allowlist are listed as "skipped".
collect --src LEAD_DIR --name NAME --out PATCH
    Write a unified diff from LEAD_DIR to <host root>/NAME into PATCH (outside
    the host root). The VM copy is untrusted: it is walked and read with
    directory file descriptors only, symlinks and special files are never
    followed, and every path component must match [A-Za-z0-9._@+=,-]+ (no
    leading "-", no "."/".."), not be .jj/.git/__pycache__ in any case or
    Unicode form, and not collide case-insensitively. Anything else is listed
    as "rejected" and left out; lead paths under a rejected VM path are listed
    as "skipped" (no removal hunks). Limits: 20000 entries, depth 64, 64 MiB of
    text; exceeding one exits 2 with no patch. Only UTF-8 text files are diffed.
    Rejected kinds include: bad name, excluded name, case collision (with lead),
    symlink, special, changed during walk, type changed, untracked lead dir,
    untracked lead file, lead symlink/special/unreadable. Export stages in a
    .rex-team-staging-* dir in the host root's parent (not VM-visible); a crash
    can leave one behind, which is safe to delete.
    Every symlink (lead tracked or VM) and every gitlink (a folder holding .git
    or .jj, either side) is also listed in "sensitive" as "PATH -> TARGET"
    (readlink text, or "gitlink"), whatever its name. A sensitive folder name
    ("dir/*") also matches the bare path "dir" or "a/Dir" (case, Unicode-folded).
    The lead MUST read the JSON "rejected", "skipped" and "sensitive" lists
    before applying.

Applying the patch is a separate manual lead step, after reading it:
    cd LEAD_DIR && patch -p1 --dry-run < PATCH && patch -p1 < PATCH
"""

import argparse
import difflib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata

import sandbox

EXCLUDED = {".jj", ".git", "__pycache__"}
# Paths that steer later tools or sessions when applied (review C4 M3). A
# match is listed in "sensitive"; the lead reads those hunks first.
# Each pattern matches at the top and below any folder ("*/" is added). The
# match is on the case-folded, Unicode-normalized path, because the Mac file
# system (APFS) ignores case and normalization: .Claude/ and CLAUDE.MD load
# there as .claude/ and CLAUDE.md (review C8 M3). Keep in step with
# lead_import.py SENSITIVE (dotfiles). A "dir/*" pattern also matches the bare
# component ("a/.Claude" with nothing after it). Every symlink and every
# gitlink (a folder holding .git or .jj) is listed in "sensitive" whatever its
# name, as "PATH -> TARGET" (readlink text, or "gitlink"), because a link can
# make a neutral folder act as .claude (review C9 M2).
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
    # More build, test and version files that run or pick code (review C10 m6).
    "tox.ini", "noxfile.py", "setup.cfg", "vite.config.*", "vitest.config.*",
    "jest.config.*", "webpack.config.*", "playwright.config.*", "rakefile", "gemfile",
    ".python-version", ".nvmrc",
)
_SENSITIVE_PATTERNS = tuple(sorted({q for p in SENSITIVE for q in (p, "*/" + p)}))


def _path_forms(path):
    forms = set()
    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        folded = unicodedata.normalize(form, path).casefold()
        forms.update((folded, unicodedata.normalize(form, folded)))
    return forms


def is_sensitive(path):
    import fnmatch
    # "path/_" lets "dir/*" match a path that ends at the component "dir".
    return any(fnmatch.fnmatchcase(form, pat)
               for probe in (path, path + "/_")
               for form in _path_forms(probe) for pat in _SENSITIVE_PATTERNS)


def sensitive_paths(paths):
    return sorted({p for p in paths if is_sensitive(p)})
MAX_BYTES = 5 * 1024 * 1024
MAX_ENTRIES = 20000
MAX_DEPTH = 64
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_NAME = 255
MAX_REL = 1024
NAME_RE = re.compile(r"[A-Za-z0-9._@+=,-]+")
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
FILE_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


class WorkspaceError(RuntimeError):
    pass


class CapError(WorkspaceError):
    pass


def _before_open(side, rel):
    """Test hook: called just before a walked file is opened for reading."""


def check_name(name):
    if (not name or name in (".", "..") or "/" in name or "\\" in name
            or "\x00" in name or name.startswith(".")):
        raise WorkspaceError(f"invalid NAME: {name!r} (one plain directory name, no leading dot)")


def fold(text):
    return unicodedata.normalize("NFC", text).casefold()


def _excluded_forms():
    return {fold(name) for name in EXCLUDED}


def is_excluded_variant(name):
    """True when name equals an excluded name after casefold and NFC/NFD/NFKC."""
    targets = _excluded_forms()
    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        normalized = unicodedata.normalize(form, name)
        if normalized.casefold() in targets or fold(normalized) in targets:
            return True
    return False


def bad_component(name):
    """Return a reason when name is not an acceptable single path component."""
    if len(name) > MAX_NAME:
        return "name too long"
    if name in (".", "..") or name.startswith("-"):
        return "bad name"
    if not NAME_RE.fullmatch(name):
        return "bad name"
    return None


def bad_rel(rel):
    """Return a reason when the slash-separated relative path is unacceptable."""
    if len(rel) > MAX_REL:
        return "path too long"
    for part in rel.split("/"):
        if part in EXCLUDED or is_excluded_variant(part):
            return "excluded name"
        why = bad_component(part)
        if why:
            return why
    return None


class Budget:
    def __init__(self):
        self.entries = 0
        self.total = 0

    def entry(self):
        self.entries += 1
        if self.entries > MAX_ENTRIES:
            raise CapError(f"more than {MAX_ENTRIES} entries; refusing")

    def read(self, count):
        self.total += count
        if self.total > MAX_TOTAL_BYTES:
            raise CapError(f"more than {MAX_TOTAL_BYTES // (1024 * 1024)} MiB of text read; refusing")


class Tree:
    """Result of a directory-fd walk: regular files, directories, and problems."""

    def __init__(self):
        self.files = {}      # rel -> (st_dev, st_ino) from the walk lstat
        self.dirs = set()
        self.links = []      # (rel, readlink text) of VM symlinks
        self.gitlinks = set()  # rel of VM folders holding .git or .jj
        self.problems = []   # (rel, kind, name_ok)


def walk(root_fd, budget, other_fold=None):
    """Walk the tree under root_fd with directory fds only; never follow symlinks.

    other_fold maps folded path -> real path of the other side; an entry whose
    folded path matches but whose real path differs is a problem.
    """
    tree = Tree()

    def problem(rel, kind, name_ok=True):
        tree.problems.append((rel, kind, name_ok))

    def scan(fd, prefix, depth):
        with os.scandir(fd) as entries:
            items = sorted(entries, key=lambda entry: entry.name)
        groups = {}
        for entry in items:
            groups.setdefault(fold(entry.name), []).append(entry.name)
        if prefix and any(fold(entry.name) in (".git", ".jj") for entry in items):
            tree.gitlinks.add(prefix[:-1])
        for entry in items:
            name = entry.name
            budget.entry()
            if name in EXCLUDED:
                continue
            rel = prefix + name
            if is_excluded_variant(name):
                problem(rel, "excluded name", bad_component(name) is None)
                continue
            why = bad_component(name) or (bad_rel(rel) if len(rel) > MAX_REL else None)
            if why:
                problem(rel, why, False)
                continue
            if len(groups[fold(name)]) > 1:
                problem(rel, "case collision")
                continue
            folded = fold(rel)
            if other_fold is not None and other_fold.get(folded, rel) != rel:
                problem(rel, "case collision with lead")
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                problem(rel, "unreadable")
                continue
            mode = info.st_mode
            if stat.S_ISLNK(mode):
                try:
                    tree.links.append((rel, os.readlink(name, dir_fd=fd)))
                except OSError:
                    tree.links.append((rel, "?"))
                problem(rel, "symlink")
            elif stat.S_ISDIR(mode):
                if depth + 1 > MAX_DEPTH:
                    raise CapError(f"directory nesting deeper than {MAX_DEPTH}: {rel!r}")
                try:
                    child = os.open(name, DIR_FLAGS, dir_fd=fd)
                except OSError:
                    problem(rel, "changed during walk")
                    continue
                try:
                    now = os.fstat(child)
                    if (now.st_dev, now.st_ino) != (info.st_dev, info.st_ino):
                        problem(rel, "changed during walk")
                        continue
                    tree.dirs.add(rel)
                    scan(child, rel + "/", depth + 1)
                finally:
                    os.close(child)
            elif stat.S_ISREG(mode):
                tree.files[rel] = (info.st_dev, info.st_ino)
            else:
                problem(rel, "special")

    scan(root_fd, "", 0)
    return tree


def open_root(path):
    """Open a directory without following a symlink; check it is the lstat'd one."""
    try:
        before = os.lstat(path)
        descriptor = os.open(path, DIR_FLAGS)
    except OSError as error:
        raise WorkspaceError(f"cannot open directory {path}: {error}") from error
    after = os.fstat(descriptor)
    if not stat.S_ISDIR(before.st_mode) or (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
        os.close(descriptor)
        raise WorkspaceError(f"directory changed while opening: {path}")
    return descriptor


def read_text(root_fd, rel, expected, budget, side="vm"):
    """Read one walked file through directory fds. Returns (text, skip_reason)."""
    _before_open(side, rel)
    *parents, leaf = rel.split("/")
    held = []
    try:
        current = root_fd
        for part in parents:
            current = os.open(part, DIR_FLAGS, dir_fd=current)
            held.append(current)
        descriptor = os.open(leaf, FILE_FLAGS, dir_fd=current)
    except OSError:
        return None, "changed or unreadable"
    finally:
        for descriptor_ in held:
            os.close(descriptor_)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != expected:
            return None, "changed during walk"
        data = stream.read(MAX_BYTES + 1)
    budget.read(len(data))
    if len(data) > MAX_BYTES:
        return None, "too large"
    if b"\x00" in data:
        return None, "binary"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return None, "not utf-8"


def split_lines(text):
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1] + "\n\\ No newline at end of file\n")
    return lines


class LeadProbe:
    """lstat lead paths component by component through dir fds; never follows links.

    probe(rel) -> (kind, info, at): kind is dir/file/symlink/special/case/unreadable/
    missing; at is the path of the component that decided it (first non-dir, or
    first missing component); info is (dev, ino) for files.
    """

    def __init__(self, root_fd):
        self.root_fd = root_fd
        self.memo = {}
        self.names = {}

    def _open_dir(self, rel):
        current = os.dup(self.root_fd)
        try:
            for part in (rel.split("/") if rel else []):
                following = os.open(part, DIR_FLAGS, dir_fd=current)
                os.close(current)
                current = following
        except BaseException:
            os.close(current)
            raise
        return current

    def probe(self, rel):
        if rel in self.memo:
            return self.memo[rel]
        parent, _, name = rel.rpartition("/")
        if parent:
            above = self.probe(parent)
            if above[0] != "dir":
                self.memo[rel] = above
                return above
        try:
            fd = self._open_dir(parent)
        except OSError:
            result = ("unreadable", None, parent or rel)
            self.memo[rel] = result
            return result
        try:
            if parent not in self.names:
                groups = {}
                with os.scandir(fd) as entries:
                    for entry in entries:
                        groups.setdefault(fold(entry.name), set()).add(entry.name)
                self.names[parent] = groups
            same = self.names[parent].get(fold(name), set())
            if name not in same:
                result = ("case" if same else "missing", None, rel)
            else:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                mode = info.st_mode
                if stat.S_ISDIR(mode):
                    result = ("dir", None, rel)
                elif stat.S_ISREG(mode):
                    result = ("file", (info.st_dev, info.st_ino), rel)
                elif stat.S_ISLNK(mode):
                    result = ("symlink", None, rel)
                else:
                    result = ("special", None, rel)
        except OSError:
            result = ("unreadable", None, rel)
        finally:
            os.close(fd)
        self.memo[rel] = result
        return result


def vm_copy_path(name):
    check_name(name)
    dest = sandbox.host_root() / name
    if dest.is_symlink() or not dest.is_dir():
        raise WorkspaceError(f"VM copy is missing or not a real directory: {dest}")
    return dest


def default_tracked_files(src):
    """List VCS-tracked files with "jj file list" (lead side only; jj is absent in the VM)."""
    try:
        done = subprocess.run(["jj", "file", "list"], cwd=src, capture_output=True,
                              text=True, check=False, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise WorkspaceError(f"cannot run 'jj file list' in {src}: {error}") from error
    if done.returncode != 0:
        raise WorkspaceError(f"'jj file list' failed in {src}: {done.stderr.strip()[:300]}")
    return [line for line in done.stdout.split("\n") if line]


# Tests replace this; it takes the resolved source directory and returns relative paths.
list_tracked = default_tracked_files


def show(rel):
    """Plain name when it passes the name rules, else repr(): used in every JSON list."""
    if len(rel) <= MAX_REL and all(bad_component(part) is None for part in rel.split("/")):
        return rel
    return repr(rel)


def _before_rename(staging, dest):
    """Test hook: called after the staging copy is complete, just before the rename."""


def _write_tree(staging, src, files):
    """Create files under staging (a path or an open dir fd) with dir fds;
    O_CREAT|O_EXCL|O_NOFOLLOW only."""
    top = os.dup(staging) if isinstance(staging, int) else os.open(staging, DIR_FLAGS)
    fds = {"": top}
    try:
        def dir_fd(rel):
            if rel in fds:
                return fds[rel]
            parent, _, leaf = rel.rpartition("/")
            parent_fd = dir_fd(parent)
            os.mkdir(leaf, 0o755, dir_fd=parent_fd)
            fds[rel] = os.open(leaf, DIR_FLAGS, dir_fd=parent_fd)
            return fds[rel]

        for rel in files:
            parent, _, leaf = rel.rpartition("/")
            target_dir = dir_fd(parent)
            with open(src / rel, "rb") as source:
                info = os.fstat(source.fileno())
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                out_fd = os.open(leaf, flags, 0o600, dir_fd=target_dir)
                with os.fdopen(out_fd, "wb") as target:
                    shutil.copyfileobj(source, target)
                    os.fchmod(target.fileno(), stat.S_IMODE(info.st_mode) & 0o777)  # no setuid/setgid/sticky
                    os.utime(target.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
    finally:
        for descriptor in fds.values():
            os.close(descriptor)


def export(src, name):
    check_name(name)
    src = Path(src).expanduser().resolve(strict=True)
    if not src.is_dir():
        raise WorkspaceError("--src must be a directory")
    root = sandbox.host_root()
    dest = root / name
    if os.path.lexists(dest):
        raise WorkspaceError(f"{dest} already exists; choose another NAME")
    if src == root or root in src.parents or src in root.parents or src == dest:
        raise WorkspaceError("--src must not overlap the host root")
    listed = list(list_tracked(src))
    if len(listed) > MAX_ENTRIES:
        raise CapError(f"more than {MAX_ENTRIES} tracked files; refusing")
    files, skipped = [], []
    for rel in sorted(set(listed)):
        why = bad_rel(rel)
        if why:
            skipped.append({"path": show(rel), "reason": f"tracked: {why}"})
            continue
        try:
            mode = os.lstat(src / rel).st_mode
        except OSError:
            skipped.append({"path": show(rel), "reason": "tracked but missing"})
            continue
        if stat.S_ISLNK(mode):  # trusted lead data, but workers get regular files only
            skipped.append({"path": show(rel), "reason": "tracked symlink (not copied)"})
            continue
        if not stat.S_ISREG(mode):
            raise WorkspaceError(f"refusing special file in source: {show(rel)}")
        files.append(rel)
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    if sandbox.vm_lead():
        # /work's parent (/) is not writable by lead: stage inside /work,
        # which agent can change at any time. So after mkdtemp every step goes
        # through fds: open the staging dir once (O_NOFOLLOW), write, fchmod,
        # rename by name with dir fds, then check the inode (review C5 B1).
        parent = root
    else:
        parent = root.parent
        if parent == root or sandbox.under_root(parent, root):
            raise WorkspaceError("cannot stage outside the host root")
    staging = Path(tempfile.mkdtemp(prefix=".rex-team-staging-", dir=parent))
    parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    staging_fd = None
    renamed = False
    try:
        staging_fd = os.open(staging.name, DIR_FLAGS, dir_fd=parent_fd)
        info = os.fstat(staging_fd)
        if info.st_dev != os.fstat(root_fd).st_dev:
            raise WorkspaceError("staging directory is not on the host root filesystem")
        _write_tree(staging_fd, src, files)
        os.fchmod(staging_fd, 0o755)
        _before_rename(staging, root / name)
        dest = root / name
        if os.path.lexists(dest):
            raise WorkspaceError(f"{dest} already exists; choose another NAME")
        os.rename(staging.name, name, src_dir_fd=parent_fd, dst_dir_fd=root_fd)
        renamed = True
        got = os.stat(name, dir_fd=root_fd, follow_symlinks=False)
        if not stat.S_ISDIR(got.st_mode) or (got.st_dev, got.st_ino) != (info.st_dev, info.st_ino):
            raise WorkspaceError(f"staging directory was replaced during export; do not use {dest}")
    except BaseException:
        if not renamed:
            shutil.rmtree(staging, ignore_errors=True)  # fd-based rmtree: does not follow links
        raise
    finally:
        for fd in (staging_fd, parent_fd, root_fd):
            if fd is not None:
                os.close(fd)
    return {"name": name, "host": str(dest), "vm": sandbox.to_vm_path(dest),
            "files": len(files), "skipped": skipped}


def _diff_text(rel, old, new):
    old_label = "a/" + rel if old is not None else "/dev/null"
    new_label = "b/" + rel if new is not None else "/dev/null"
    for label in (old_label, new_label):
        if any(char in label for char in "\r\t\n"):
            raise WorkspaceError(f"unsafe header label {label!r}")
    diff = list(difflib.unified_diff(
        split_lines(old or ""), split_lines(new or ""), old_label, new_label))
    if not diff:
        return ""
    for line, prefix, label in ((diff[0], "--- ", old_label), (diff[1], "+++ ", new_label)):
        if line != f"{prefix}{label}\n":
            raise WorkspaceError(f"unexpected diff header {line!r}")
    return "".join(line if line.endswith("\n") else line + "\n" for line in diff)


def collect(src, name, out):
    src = Path(src).expanduser().resolve(strict=True)
    dest = vm_copy_path(name)
    root = sandbox.host_root()
    out = Path(out).expanduser()
    out_resolved = Path(os.path.realpath(out.absolute()))
    if sandbox.under_root(out_resolved, root):
        raise WorkspaceError(f"PATCH must be outside the host root {root}: {out_resolved}")
    if out.is_symlink() or out_resolved.is_dir():
        raise WorkspaceError(f"PATCH must be a plain file path: {out}")

    listed = set(list_tracked(src))
    if len(listed) > MAX_ENTRIES:
        raise CapError(f"more than {MAX_ENTRIES} tracked files; refusing")
    skipped = []
    tracked = set()
    for rel in sorted(listed):
        why = bad_rel(rel)
        if why:
            skipped.append({"path": show(rel), "reason": f"lead tracked: {why}"})
        else:
            tracked.add(rel)
    tracked_dirs = set()
    for rel in tracked:
        parts = rel.split("/")
        tracked_dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
    budget = Budget()
    lead_fd = open_root(src)
    vm_fd = None
    temporary = out_resolved.with_name(out_resolved.name + ".tmp")
    try:
        vm_fd = open_root(dest)
        lead = LeadProbe(lead_fd)
        lead_fold = {fold(rel): rel for rel in [*tracked, *tracked_dirs]}
        vm_tree = walk(vm_fd, budget, other_fold=lead_fold)

        lead_files = {}
        lead_links = []
        prefixes = set()
        for rel in sorted(tracked_dirs):  # nested repo in the lead checkout
            if lead.probe(rel)[0] == "dir" and any(
                    os.path.lexists(src / rel / marker) for marker in (".git", ".jj")):
                lead_links.append((rel, "gitlink"))
        for rel in sorted(tracked):
            kind, info, at = lead.probe(rel)
            if kind == "file":
                lead_files[rel] = info
            elif kind in ("symlink", "special", "unreadable", "case", "dir"):
                skipped.append({"path": show(rel), "reason": f"lead {kind}"})
                prefixes.add(rel)
                if kind == "symlink" and at == rel:
                    try:
                        lead_links.append((rel, os.readlink(src / rel)))
                    except OSError:
                        lead_links.append((rel, "?"))

        rejected = [{"path": rel if ok else repr(rel), "kind": kind}
                    for rel, kind, ok in vm_tree.problems]
        prefixes |= {rel for rel, _, ok in vm_tree.problems if ok}
        prefixes |= {lead_fold[fold(rel)] for rel, _, ok in vm_tree.problems
                     if ok and fold(rel) in lead_fold}  # lead path that a rejected entry shadows

        def under_rejected(rel):
            parts = rel.split("/")
            return any("/".join(parts[:i]) in prefixes for i in range(1, len(parts) + 1))

        def reject(rel, kind):
            if not under_rejected(rel):
                rejected.append({"path": show(rel), "kind": kind})
            prefixes.add(rel)

        for rel in sorted(vm_tree.dirs):
            if rel in tracked and not under_rejected(rel):
                reject(rel, "type changed")
        for rel in sorted(vm_tree.files):
            if under_rejected(rel):
                continue
            kind, _, at = lead.probe(rel)
            if kind in ("symlink", "special", "unreadable"):
                reject(at, f"lead {kind}")
            elif kind == "case":
                reject(at, "case collision with lead")
            elif kind == "dir":
                reject(rel, "type changed")
            elif kind == "file":
                if at != rel:
                    reject(at, "type changed")
                elif rel not in tracked:
                    reject(rel, "untracked lead file")
            else:  # missing: the deepest existing lead dir must hold a tracked file
                existing = at.rpartition("/")[0]
                if existing and existing not in tracked_dirs:
                    reject(existing, "untracked lead dir")

        added, removed, changed = [], [], []
        out_resolved.parent.mkdir(parents=True, exist_ok=True)
        with open(temporary, "w", encoding="utf-8", newline="") as stream:
            for rel in sorted(set(lead_files) | set(vm_tree.files)):
                if under_rejected(rel):
                    if rel in lead_files:
                        skipped.append({"path": show(rel), "reason": "under rejected VM path"})
                    continue
                old = new = None
                if rel in lead_files:
                    old, why = read_text(lead_fd, rel, lead_files[rel], budget, "lead")
                    if old is None:
                        skipped.append({"path": show(rel), "reason": f"lead {why}"})
                        continue
                if rel in vm_tree.files:
                    new, why = read_text(vm_fd, rel, vm_tree.files[rel], budget, "vm")
                    if new is None:
                        if why.startswith("changed"):
                            rejected.append({"path": show(rel), "kind": why})
                        else:
                            skipped.append({"path": show(rel), "reason": f"vm {why}"})
                        continue
                if old == new:
                    continue
                text = _diff_text(rel, old, new)
                if not text:  # only an empty file added or removed: no hunk to express
                    skipped.append({"path": show(rel), "reason": "empty file added or removed"})
                    continue
                stream.write(text)
                if old is not None and new is not None:
                    changed.append(show(rel))
                elif new is not None:
                    added.append(show(rel))
                else:
                    removed.append(show(rel))
        os.replace(temporary, out_resolved)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    finally:
        os.close(lead_fd)
        if vm_fd is not None:
            os.close(vm_fd)
    links = lead_links + vm_tree.links + [(rel, "gitlink") for rel in sorted(vm_tree.gitlinks)]
    return {
        "patch": str(out_resolved), "name": name,
        "changed": changed, "added": added, "removed": removed,
        "rejected": rejected, "skipped": skipped,
        "sensitive": sorted(set(
            sensitive_paths(
                [p for group in (changed, added, removed) for p in group if isinstance(p, str)])
            + [f"{show(rel)} -> {show(target)}" for rel, target in links])),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("export", "collect"):
        command = commands.add_parser(name)
        command.add_argument("--src", required=True, help="lead checkout")
        command.add_argument("--name", required=True, help="directory name under the host root")
        if name == "collect":
            command.add_argument("--out", required=True, help="patch file (outside the host root)")
    args = parser.parse_args(argv)
    try:
        if args.command == "export":
            output = export(args.src, args.name)
        else:
            output = collect(args.src, args.name, args.out)
    except (WorkspaceError, OSError, ValueError) as error:
        parser.exit(2, f"error: {error}\n")
    print(json.dumps(output))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
