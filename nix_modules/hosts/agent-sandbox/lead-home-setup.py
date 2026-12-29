#!/usr/bin/env python3
"""Make /home/lead root-owned and sane (review C9 M1; plan 10.23).

Run as root by system.activationScripts.leadHome. The lead must not be able
to put a file at the top of its home that the next lead session runs (rc
files, shell snapshot input). So the home is root:lead 0750 (lead cannot
create or rename top-level entries) and the top level holds only:
  - lead-owned folders (KEEP), made 0700 when missing;
  - empty root-owned 0444 rc files (RC);
nothing else. Anything else is MOVED to a root-only quarantine folder; it is
never deleted.

Root never opens, chowns or chmods a path that lead controls below the home:
dir fds only (O_DIRECTORY|O_NOFOLLOW), lstat without following, rename with
src_dir_fd/dst_dir_fd. The one lead file move (.claude.json migration) runs
as lead, through setpriv.

--claude-dir PATH: second mode (review C10 B1; plan 10.26). Run by
lead-claude as root at each start, after every lead process is ended. It
cleans ~/.claude (CLAUDE_CONFIG_DIR) with the same method: only what Claude
Code writes itself stays (CLAUDE_KEEP_*); every other name goes to
<quarantine>/<UTC time>/claude/; `skills` is always replaced by a fresh
root-owned folder with the one root link; `projects/<dir>/` loses memory,
settings and CLAUDE.md style entries. With --sticky ~/.claude becomes
root:<lead gid> 01770 with root-owned placeholders that lead cannot rename or
delete; without it the folder is lead:lead 0700. Any failure exits non-zero.

--lead-dirs (with --home; review C10 M1; plan 10.26): third step, run by
lead-claude together with --claude-dir in ONE run (one quarantine time
folder, <quarantine>/<time>/home/...). Folders that lead keeps must not load
lead code into later approved commands: every entry of ~/.config moves (jj
reads the root-owned JJ_CONFIG instead; nothing else in this repo needs
~/.config), ~/.local keeps only `state`, and ~/repos/<r>/.jj/repo/config.toml
moves (a jj repo config can set a pager, diff tool, fix.tools and the
signing program, and beats JJ_CONFIG). This is done for every folder at
every depth below ~/repos, because git status in a repo also runs git in a
nested repo (a gitlink) with the nested config. In each git folder (.git and
.jj/repo/store/git) hooks, commondir, config.worktree and info/attributes
move, and config is written again with only the keys in GIT_KEEP (review C11
M1: a filter driver or diff.external there runs a program on a plain git
status or diff). A .git, .jj, .jj/repo or ~/repos entry that is a link or a
file moves: it points at a folder that is not cleaned. So does a
.jj/repo/store/git_target that names another git folder than the two above.
This means that jj workspaces, git worktrees and submodules below ~/repos do
not survive a start. A folder that is too deep, or on another filesystem (a
btrfs subvolume), moves too: the lead must not be able to stop the next start.
Links are never followed. A missing folder is skipped.

--no-root: skip chown and setpriv (tests run as a normal user).
--migrate PATH (internal): the lead-side migration, run under setpriv.
"""
import argparse
import os
import re
import stat
import subprocess
import sys
import time

KEEP = [".claude", ".claude-tmp", ".lead-outbox", "repos", "patches", "tmp",
        ".cache", ".config", ".local", ".optmem", ".ssh"]
RC = [".bashrc", ".bash_profile", ".profile", ".bash_login", ".zshrc",
      ".zprofile", ".zshenv"]

# ~/.claude (--claude-dir). Regular files Claude Code writes itself:
CLAUDE_KEEP_FILES = [".claude.json", ".credentials.json", "history.jsonl",
                     ".last-cleanup", ".storage-write.lock",
                     ".oauth_refresh.lock", ".oauth_refresh.lock.owner",
                     ".credentials.json.sealed"]
CLAUDE_KEEP_DIRS = ["backups", "file-history", "paste-cache", "projects",
                    "sessions", "state", "todos", "statsig", "tasks", "debug"]
# Everything else is quarantined, among it the folders Claude Code runs
# files from without a prompt (session-env, shell-snapshots, jobs, daemon,
# daemon.json, rm-guard) and settings.json, CLAUDE.md, agents, commands, ...
SKILLS_LINK = ("rex-team", "/etc/lead/skills/rex-team")
# Root-made placeholders with --sticky: name -> content (None = folder).
CLAUDE_PLACEHOLDERS = {"settings.json": b"{}\n", "CLAUDE.md": b"",
                       "agents": None, "commands": None,
                       "output-styles": None, "hooks": None, "rules": None}
# Names below projects/<dir>/ that steer a later session (lower case).
PROJECT_BAD = {"memory", "memory.md", "claude.md", "claude.local.md",
               "settings.json", "settings.local.json", ".claude", "agents",
               "commands", "skills", "hooks"}
PROJECTS_MAX = 10000

# .git/config keys that stay. None of them names a program. Every other
# section and key is dropped, so a new git key is dropped too.
GIT_KEEP = {
    "core": {"repositoryformatversion", "filemode", "bare",
             "logallrefupdates", "ignorecase", "precomposeunicode",
             "symlinks"},
    "extensions": {"objectformat", "refstorage", "relativeworktrees"},
    "remote": {"url", "pushurl", "fetch", "tagopt", "prune"},
    "branch": {"remote", "merge", "rebase"},
}
GIT_SUBSECTIONS = {"remote", "branch"}  # these need a name, the others none
# Strict on purpose: no quote, backslash, comment sign, space or control
# character, so git reads exactly what is written back.
GIT_SECTION = re.compile(r'\[([A-Za-z]+)(?: "([A-Za-z0-9._/@+-]+)")?\]')
GIT_LINE = re.compile(r"([A-Za-z][A-Za-z0-9-]*)[ \t]*=[ \t]*"
                      r"([A-Za-z0-9._/:@+*^~%?=,-]*)")
GIT_CONFIG_MAX = 256 * 1024
# A folder deeper than this below ~/repos moves (the walk is recursive).
REPOS_MAX_DEPTH = 100
# The only git folders jj may use: its own store, or the colocated .git.
JJ_GIT_TARGETS = (b"git", b"../../../.git")

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def say(msg):
    """One line on stderr. stdout belongs to Claude (lead-claude -p with JSON
    output). Messages hold lead-chosen file names and go to the user's Mac
    terminal, so every non-printable or non-ASCII character is escaped."""
    line = str(msg).encode("unicode_escape").decode("ascii")
    print("lead-home-setup: " + line, file=sys.stderr, flush=True)


def lstat(name, dir_fd):
    try:
        return os.lstat(name, dir_fd=dir_fd)
    except FileNotFoundError:
        return None


def migrate(home):
    """As lead: move ~/.claude.json to ~/.claude/.claude.json (no clobber,
    no follow) when the source is a regular file and the target is absent."""
    parent, name = os.path.split(home.rstrip("/"))
    pfd = os.open(parent or "/", DIR_FLAGS)
    try:
        hfd = os.open(name, DIR_FLAGS, dir_fd=pfd)
    finally:
        os.close(pfd)
    try:
        src = lstat(".claude.json", hfd)
        cst = lstat(".claude", hfd)
        if src is None or not stat.S_ISREG(src.st_mode):
            return
        if cst is None or not stat.S_ISDIR(cst.st_mode):
            return
        cfd = os.open(".claude", DIR_FLAGS, dir_fd=hfd)
        try:
            if lstat(".claude.json", cfd) is not None:
                return
            # link() never replaces an existing name and does not follow.
            os.link(".claude.json", ".claude.json", src_dir_fd=hfd,
                    dst_dir_fd=cfd, follow_symlinks=False)
            os.unlink(".claude.json", dir_fd=hfd)
            say("migrated ~/.claude.json to ~/.claude/.claude.json")
        finally:
            os.close(cfd)
    finally:
        os.close(hfd)


class Quarantine:
    def __init__(self, path, home_dev, no_root):
        self.path = path
        self.home_dev = home_dev
        self.no_root = no_root
        self.root_fd = None
        self.sub_fd = None
        self.sub_name = None

    def open_root(self):
        parent, name = os.path.split(self.path.rstrip("/"))
        pfd = os.open(parent, DIR_FLAGS)
        try:
            if lstat(name, pfd) is None:
                os.mkdir(name, 0o700, dir_fd=pfd)
            fd = os.open(name, DIR_FLAGS, dir_fd=pfd)
        finally:
            os.close(pfd)
        st = os.fstat(fd)
        if st.st_uid != os.geteuid():
            raise SystemExit("quarantine not owned by us: " + self.path)
        if not self.no_root:
            os.fchown(fd, 0, 0)
        os.fchmod(fd, 0o700)
        if st.st_dev != self.home_dev:
            os.close(fd)
            raise SystemExit("quarantine %s is on another filesystem than the "
                             "home; refusing" % self.path)
        self.root_fd = fd

    def dest(self, rel):
        """fd of <time folder>/<rel...>, made 0700 as needed."""
        fd = self.sub()
        opened = []
        try:
            for part in rel:
                if lstat(part, fd) is None:
                    os.mkdir(part, 0o700, dir_fd=fd)
                nfd = os.open(part, DIR_FLAGS, dir_fd=fd)
                opened.append(nfd)
                fd = nfd
            return os.dup(fd)
        finally:
            for o in opened:
                os.close(o)

    def move_to(self, name, src_fd, rel):
        dfd = self.dest(rel)
        try:
            os.rename(name, name, src_dir_fd=src_fd, dst_dir_fd=dfd)
        finally:
            os.close(dfd)
        say("quarantined %s -> %s/%s/%s" % (
            name, self.path, self.sub_name, "/".join(list(rel) + [name])))

    def sub(self):
        if self.sub_fd is not None:
            return self.sub_fd
        base = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        name = base
        try:
            os.mkdir(name, 0o700, dir_fd=self.root_fd)
        except FileExistsError:
            name = "%s-%d" % (base, os.getpid())
            os.mkdir(name, 0o700, dir_fd=self.root_fd)
        self.sub_fd = os.open(name, DIR_FLAGS, dir_fd=self.root_fd)
        self.sub_name = name
        return self.sub_fd

    def move(self, name, home_fd):
        sfd = self.sub()
        os.rename(name, name, src_dir_fd=home_fd, dst_dir_fd=sfd)
        say("quarantined %s -> %s/%s/%s" % (name, self.path, self.sub_name, name))


def make_keep(name, home_fd, uid, gid, no_root):
    os.mkdir(name, 0o700, dir_fd=home_fd)
    fd = os.open(name, DIR_FLAGS, dir_fd=home_fd)
    try:
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
            raise SystemExit("new folder %s is not ours" % name)
        if not no_root:
            os.fchown(fd, uid, gid)
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)
    say("made folder %s (%d:%d 0700)" % (name, uid, gid))


def make_rc(name, home_fd, no_root):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                 | os.O_CLOEXEC, 0o444, dir_fd=home_fd)
    try:
        if not no_root:
            os.fchown(fd, 0, 0)
        os.fchmod(fd, 0o444)
    finally:
        os.close(fd)
    say("made empty rc file %s (root 0444)" % name)


def rc_ok(st):
    return (stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
            and st.st_size == 0 and st.st_nlink == 1)


def own_ok(st):
    return st.st_uid == os.geteuid()


def placeholder_ok(name, st, dfd):
    """True for a placeholder that an earlier run made (ours): owned by us
    (root; the test user with --no-root), exact type, mode, size, one link,
    and an empty folder for folders. Content is not read."""
    want = CLAUDE_PLACEHOLDERS[name]
    if not own_ok(st):
        return False
    if want is None:
        if not stat.S_ISDIR(st.st_mode) or (st.st_mode & 0o7777) != 0o555:
            return False
        fd = os.open(name, DIR_FLAGS, dir_fd=dfd)
        try:
            return own_ok(os.fstat(fd)) and not os.listdir(fd)
        finally:
            os.close(fd)
    return (stat.S_ISREG(st.st_mode) and (st.st_mode & 0o7777) == 0o444
            and st.st_nlink == 1 and st.st_size == len(want))


def make_placeholder(name, dfd, no_root):
    want = CLAUDE_PLACEHOLDERS[name]
    if want is None:
        os.mkdir(name, 0o755, dir_fd=dfd)
        fd = os.open(name, DIR_FLAGS, dir_fd=dfd)
        mode = 0o555
    else:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                     | os.O_CLOEXEC, 0o444, dir_fd=dfd)
        mode = 0o444
    try:
        if not own_ok(os.fstat(fd)):
            raise SystemExit("new placeholder %s is not ours" % name)
        if want:
            os.write(fd, want)
        if not no_root:
            os.fchown(fd, 0, 0)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    say("made placeholder %s (root %04o)" % (name, mode))


def make_skills(dfd, no_root):
    os.mkdir("skills", 0o755, dir_fd=dfd)
    fd = os.open("skills", DIR_FLAGS, dir_fd=dfd)
    try:
        if not own_ok(os.fstat(fd)):
            raise SystemExit("new folder skills is not ours")
        if not no_root:
            os.fchown(fd, 0, 0)
        os.fchmod(fd, 0o755)
        os.symlink(SKILLS_LINK[1], SKILLS_LINK[0], dir_fd=fd)
    finally:
        os.close(fd)
    say("made root-owned skills with link %s -> %s" % SKILLS_LINK)


def clean_projects(cfd, q):
    """projects/<dir>/: move the entries that steer a later session."""
    st = lstat("projects", cfd)
    if st is None or not stat.S_ISDIR(st.st_mode):
        return
    pfd = os.open("projects", DIR_FLAGS, dir_fd=cfd)
    try:
        names = os.listdir(pfd)
        if len(names) > PROJECTS_MAX:
            say("projects has %d entries (over %d): quarantining all of it"
                % (len(names), PROJECTS_MAX))
            q.move_to("projects", cfd, ("claude",))
            return
        for d in sorted(names):
            dst = lstat(d, pfd)
            if dst is None:
                continue
            if not stat.S_ISDIR(dst.st_mode):
                # A link or file between the project folders: never followed.
                if stat.S_ISLNK(dst.st_mode):
                    q.move_to(d, pfd, ("claude", "projects"))
                continue
            dfd = os.open(d, DIR_FLAGS, dir_fd=pfd)
            try:
                for n in sorted(os.listdir(dfd)):
                    if n.lower() in PROJECT_BAD:
                        q.move_to(n, dfd, ("claude", "projects", d))
            finally:
                os.close(dfd)
    finally:
        os.close(pfd)


_Q = None


def get_q(a, dev):
    """The one quarantine of this run, opened on first use. Every folder we
    move out of must be on its filesystem (rename)."""
    global _Q
    if _Q is None:
        _Q = Quarantine(a.quarantine, dev, a.no_root)
        _Q.open_root()
    elif _Q.home_dev != dev:
        raise SystemExit("a folder is on another filesystem than the first one")
    return _Q


def open_sub(name, fd):
    """Open folder NAME below fd without following; None when missing or not
    a folder (a link is never followed)."""
    st = lstat(name, fd)
    if st is None or not stat.S_ISDIR(st.st_mode):
        return None
    return os.open(name, DIR_FLAGS, dir_fd=fd)


def clean_git_config(data):
    """bytes of a git config -> bytes with only the GIT_KEEP entries. The
    result is built from the parsed parts, never copied from the input."""
    out, section, header, written = [], None, "", None
    for raw in data.decode("utf-8", "replace").split("\n"):
        line = raw.strip(" \t\r")
        if line.startswith("["):
            section = None
            m = GIT_SECTION.fullmatch(line)
            if m:
                name, sname = m.group(1).lower(), m.group(2)
                if name in GIT_KEEP and (sname is not None) == (name in GIT_SUBSECTIONS):
                    section = name
                    header = "[%s]" % name if sname is None else '[%s "%s"]' % (name, sname)
            continue
        m = GIT_LINE.fullmatch(line)
        if section is None or not m:
            continue
        key, value = m.group(1), m.group(2)
        if key.lower() not in GIT_KEEP[section]:
            continue
        # "helper::address" runs git-remote-<helper> (ext:: runs a command).
        if (key.lower() in ("url", "pushurl", "remote")
                and ("::" in value or value.startswith("-"))):
            continue
        if written != header:
            out.append(header)
            written = header
        out.append("\t%s = %s" % (key, value))
    return "".join(x + "\n" for x in out).encode("ascii")


def rewrite_git_config(gfd, rel, a, q):
    """Keep .git/config only if clean_git_config leaves it unchanged; else
    move it to the quarantine and write the clean text as a new file."""
    st = lstat("config", gfd)
    if st is None:
        return
    data = None
    if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_size <= GIT_CONFIG_MAX:
        fd = os.open("config", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                     | os.O_CLOEXEC, dir_fd=gfd)
        try:
            data = os.read(fd, GIT_CONFIG_MAX + 1)
            while len(data) < st.st_size:
                more = os.read(fd, st.st_size - len(data))
                if not more:
                    break
                data += more
        finally:
            os.close(fd)
    clean = None if data is None else clean_git_config(data)
    if clean is not None and clean == data:
        return
    q.move_to("config", gfd, rel)
    if clean is None:  # a link, a special or a very large file: nothing kept
        return
    fd = os.open("config", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                 | os.O_CLOEXEC, 0o600, dir_fd=gfd)
    try:
        while clean:
            clean = clean[os.write(fd, clean):]
        if not a.no_root:
            os.fchown(fd, a.lead_uid, a.lead_gid)
        os.fchmod(fd, 0o644)
    finally:
        os.close(fd)
    say("wrote %s/config with the allowed keys only" % "/".join(rel[1:]))


def clean_git_dir(cur, rel, a, q):
    """Clean the git folder open at CUR."""
    # hooks: git runs these (C11 judge MAJOR-2); commondir and
    # config.worktree add config from a place that is not cleaned here.
    for name in ("hooks", "commondir", "config.worktree"):
        if lstat(name, cur) is not None:
            q.move_to(name, cur, rel)
    st = lstat("info", cur)
    if st is not None and not stat.S_ISDIR(st.st_mode):
        q.move_to("info", cur, rel)
    elif st is not None:
        ifd = os.open("info", DIR_FLAGS, dir_fd=cur)
        try:
            if lstat("attributes", ifd) is not None:
                q.move_to("attributes", ifd, rel + ("info",))
        finally:
            os.close(ifd)
    rewrite_git_config(cur, rel, a, q)


def open_real(name, fd, rel, q, hdev):
    """fd of the folder NAME below fd, or None when missing. Anything else
    there moves to the quarantine."""
    st = lstat(name, fd)
    if st is None:
        return None
    if not stat.S_ISDIR(st.st_mode):
        q.move_to(name, fd, rel)
        return None
    nfd = os.open(name, DIR_FLAGS, dir_fd=fd)
    if os.fstat(nfd).st_dev != hdev:
        # Nothing can be moved out of it. The folder itself can, when it is a
        # btrfs subvolume (lead can make one); a mount fails here (closed).
        os.close(nfd)
        q.move_to(name, fd, rel)
        return None
    return nfd


def clean_jj(jfd, rel, a, q, hdev):
    """Clean the .jj folder open at JFD."""
    if lstat("workspace-config.toml", jfd) is not None:
        q.move_to("workspace-config.toml", jfd, rel)
    rfd = open_real("repo", jfd, rel, q, hdev)
    if rfd is None:
        return
    try:
        rel += ("repo",)
        if lstat("config.toml", rfd) is not None:
            q.move_to("config.toml", rfd, rel)
        sfd = open_real("store", rfd, rel, q, hdev)
        if sfd is None:
            return
        try:
            st = lstat("git_target", sfd)
            if st is not None and not jj_target_ok(st, sfd):
                q.move_to("git_target", sfd, rel + ("store",))
            gfd = open_real("git", sfd, rel + ("store",), q, hdev)
            if gfd is not None:
                try:
                    clean_git_dir(gfd, rel + ("store", "git"), a, q)
                finally:
                    os.close(gfd)
        finally:
            os.close(sfd)
    finally:
        os.close(rfd)


def jj_target_ok(st, sfd):
    """True if git_target names a git folder that clean_tree cleans."""
    if not stat.S_ISREG(st.st_mode) or st.st_size > 64:
        return False
    fd = os.open("git_target", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                 | os.O_CLOEXEC, dir_fd=sfd)
    try:
        return os.read(fd, 65).rstrip(b"\n") in JJ_GIT_TARGETS
    finally:
        os.close(fd)


def clean_tree(fd, rel, a, q, hdev):
    """Walk the folder open at FD and clean every .git and .jj in it."""
    for name in sorted(os.listdir(fd)):
        st = lstat(name, fd)
        if st is None:
            continue
        special = name in (".git", ".jj")
        if not special and not stat.S_ISDIR(st.st_mode):
            # A link directly in ~/repos is a repo that lives elsewhere.
            if len(rel) == 2 and stat.S_ISLNK(st.st_mode):
                q.move_to(name, fd, rel)
            continue
        if not special and len(rel) >= REPOS_MAX_DEPTH:
            q.move_to(name, fd, rel)
            continue
        nfd = open_real(name, fd, rel, q, hdev)
        if nfd is None:
            continue
        try:
            if name == ".git":
                clean_git_dir(nfd, rel + (name,), a, q)
            elif name == ".jj":
                clean_jj(nfd, rel + (name,), a, q, hdev)
            else:
                clean_tree(nfd, rel + (name,), a, q, hdev)
        finally:
            os.close(nfd)


def lead_dirs(a):
    home = a.home.rstrip("/")
    parent, hname = os.path.split(home)
    pfd = os.open(parent, DIR_FLAGS)
    try:
        hfd = os.open(hname, DIR_FLAGS, dir_fd=pfd)
    finally:
        os.close(pfd)
    try:
        hdev = os.fstat(hfd).st_dev
        q = get_q(a, hdev)
        for name, keep in ((".config", ()), (".local", ("state",))):
            st = lstat(name, hfd)
            if st is None:
                continue
            if not stat.S_ISDIR(st.st_mode):
                q.move_to(name, hfd, ("home",))
                make_keep(name, hfd, a.lead_uid, a.lead_gid, a.no_root)
                continue
            fd = os.open(name, DIR_FLAGS, dir_fd=hfd)
            try:
                if os.fstat(fd).st_dev != hdev:
                    raise SystemExit("~/%s is on another filesystem" % name)
                for n in sorted(os.listdir(fd)):
                    es = lstat(n, fd)
                    if es is None:
                        continue
                    if n in keep and stat.S_ISDIR(es.st_mode):
                        continue
                    q.move_to(n, fd, ("home", name))
            finally:
                os.close(fd)
        rfd = open_sub("repos", hfd)
        if rfd is None:
            return
        try:
            clean_tree(rfd, ("home", "repos"), a, q, hdev)
        finally:
            os.close(rfd)
    finally:
        os.close(hfd)


def claude_dir(a):
    path = a.claude_dir.rstrip("/")
    parent, name = os.path.split(path)
    pfd = os.open(parent, DIR_FLAGS)
    try:
        pst = os.fstat(pfd)
        if lstat(name, pfd) is None:
            os.mkdir(name, 0o700, dir_fd=pfd)
            say("made %s" % path)
        cfd = os.open(name, DIR_FLAGS, dir_fd=pfd)  # ELOOP on a symlink
    finally:
        os.close(pfd)
    try:
        cst = os.fstat(cfd)
        if not stat.S_ISDIR(cst.st_mode):
            raise SystemExit("%s is not a folder" % path)
        if cst.st_dev != pst.st_dev:
            raise SystemExit("%s is on another filesystem than its parent" % path)
        q = get_q(a, cst.st_dev)

        for name in sorted(os.listdir(cfd)):
            st = lstat(name, cfd)
            if st is None:
                continue
            if name in CLAUDE_KEEP_FILES:
                ok = stat.S_ISREG(st.st_mode)
            elif name in CLAUDE_KEEP_DIRS:
                ok = stat.S_ISDIR(st.st_mode)
            elif a.sticky and name in CLAUDE_PLACEHOLDERS:
                ok = placeholder_ok(name, st, cfd)
            else:
                ok = False  # includes skills: always replaced
            if not ok:
                q.move_to(name, cfd, ("claude",))
        clean_projects(cfd, q)

        # fchown/fchmod on the dir fd are root's only touch of a lead path.
        if a.sticky:
            if not a.no_root:
                os.fchown(cfd, 0, a.lead_gid)
            os.fchmod(cfd, 0o1770)
            say("%s is root:%d 01770" % (path, a.lead_gid))
            for n in CLAUDE_PLACEHOLDERS:
                if lstat(n, cfd) is None:
                    make_placeholder(n, cfd, a.no_root)
        else:
            if not a.no_root:
                os.fchown(cfd, a.lead_uid, a.lead_gid)
            os.fchmod(cfd, 0o700)
            say("%s is %d:%d 0700" % (path, a.lead_uid, a.lead_gid))
        make_skills(cfd, a.no_root)
    finally:
        os.close(cfd)
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default="/home/lead")
    ap.add_argument("--quarantine", default="/var/lib/lead-quarantine")
    ap.add_argument("--lead-uid", type=int, default=1001)
    ap.add_argument("--lead-gid", type=int, default=1001)
    ap.add_argument("--claude-dir", metavar="PATH")
    ap.add_argument("--lead-dirs", action="store_true")
    ap.add_argument("--sticky", action="store_true")
    ap.add_argument("--no-root", action="store_true")
    ap.add_argument("--setpriv", default="setpriv")
    ap.add_argument("--env", default="env")
    ap.add_argument("--migrate", metavar="HOME", help=argparse.SUPPRESS)
    a = ap.parse_args()

    if a.migrate:
        migrate(a.migrate)
        return 0

    if a.claude_dir or a.lead_dirs:
        try:
            if a.lead_dirs:
                lead_dirs(a)
            if a.claude_dir:
                claude_dir(a)
            return 0
        except SystemExit:
            raise
        except Exception as e:  # fail closed: lead-claude must not start
            say("ERROR: %s: %s" % (type(e).__name__, e))
            return 1

    home = a.home.rstrip("/")
    parent, hname = os.path.split(home)
    pfd = os.open(parent, DIR_FLAGS)
    try:
        if lstat(hname, pfd) is None:
            os.mkdir(hname, 0o700, dir_fd=pfd)
            say("made %s" % home)
        hfd = os.open(hname, DIR_FLAGS, dir_fd=pfd)
    finally:
        os.close(pfd)

    st = os.fstat(hfd)

    # Migration (as lead) only while the home is not yet root-owned. It needs
    # a lead-writable home, so it runs before the close, but nothing in it
    # may stop the script (review C10 m3).
    try:
        if a.no_root:
            migrate(home)
        elif st.st_uid != 0:
            cmd = [a.env, "-i", a.setpriv,
                   "--reuid=%d" % a.lead_uid, "--regid=%d" % a.lead_gid,
                   "--clear-groups", "--inh-caps=-all", "--bounding-set=-all",
                   "--no-new-privs", "--",
                   sys.executable, "-I", os.path.abspath(__file__),
                   "--migrate", home]
            # A failed migration: ~/.claude.json then goes to the quarantine
            # (root can put it back by hand) and the login must be done again.
            if subprocess.run(cmd, cwd="/").returncode != 0:
                say("WARNING: ~/.claude.json migration failed; it goes to the quarantine")
    except Exception as e:
        say("WARNING: ~/.claude.json migration failed (%s: %s)" % (type(e).__name__, e))
    # Close the home to lead before any step that can fail: an error below
    # then leaves the home closed (fail closed, review C10 m3).
    if not a.no_root:
        os.fchown(hfd, 0, a.lead_gid)
    os.fchmod(hfd, 0o750)
    say("home %s is root:%d 0750" % (home, a.lead_gid))

    q = Quarantine(a.quarantine, st.st_dev, a.no_root)
    q.open_root()

    for name in sorted(os.listdir(hfd)):
        s = lstat(name, hfd)
        if s is None:
            continue  # gone since listdir
        if name in KEEP:
            if not stat.S_ISDIR(s.st_mode):
                q.move(name, hfd)
        elif name in RC:
            if not rc_ok(s):
                q.move(name, hfd)
        else:
            q.move(name, hfd)

    for name in KEEP:
        if lstat(name, hfd) is None:
            make_keep(name, hfd, a.lead_uid, a.lead_gid, a.no_root)
    for name in RC:
        if lstat(name, hfd) is None:
            make_rc(name, hfd, a.no_root)
    return 0


def run():
    """main() with every error message sent through say(): a plain SystemExit
    text or a traceback would print lead-chosen names unescaped."""
    try:
        return main()
    except SystemExit as e:
        if not isinstance(e.code, str):
            raise
        say("ERROR: " + e.code)
    except Exception as e:
        say("ERROR: %s: %s" % (type(e).__name__, e))
    return 1


if __name__ == "__main__":
    sys.exit(run())
