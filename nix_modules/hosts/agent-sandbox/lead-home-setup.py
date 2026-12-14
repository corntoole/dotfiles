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

--no-root: skip chown and setpriv (tests run as a normal user).
--migrate PATH (internal): the lead-side migration, run under setpriv.
"""
import argparse
import os
import stat
import subprocess
import sys
import time

KEEP = [".claude", ".claude-tmp", ".lead-outbox", "repos", "patches", "tmp",
        ".cache", ".config", ".local", ".optmem", ".ssh"]
RC = [".bashrc", ".bash_profile", ".profile", ".bash_login", ".zshrc",
      ".zprofile", ".zshenv"]

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def say(msg):
    print("lead-home-setup: " + msg, flush=True)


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", default="/home/lead")
    ap.add_argument("--quarantine", default="/var/lib/lead-quarantine")
    ap.add_argument("--lead-uid", type=int, default=1001)
    ap.add_argument("--lead-gid", type=int, default=1001)
    ap.add_argument("--no-root", action="store_true")
    ap.add_argument("--setpriv", default="setpriv")
    ap.add_argument("--env", default="env")
    ap.add_argument("--migrate", metavar="HOME", help=argparse.SUPPRESS)
    a = ap.parse_args()

    if a.migrate:
        migrate(a.migrate)
        return 0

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
    q = Quarantine(a.quarantine, st.st_dev, a.no_root)
    q.open_root()

    # Migration (as lead) only while the home is not yet root-owned.
    if a.no_root:
        migrate(home)
    elif st.st_uid != 0:
        cmd = [a.env, "-i", a.setpriv,
               "--reuid=%d" % a.lead_uid, "--regid=%d" % a.lead_gid,
               "--clear-groups", "--inh-caps=-all", "--bounding-set=-all",
               "--no-new-privs", "--",
               sys.executable, "-I", os.path.abspath(__file__),
               "--migrate", home]
        # A failed migration must not stop the script before the home is
        # closed: ~/.claude.json then goes to the quarantine (root can put
        # it back by hand) and the login must be done again.
        if subprocess.run(cmd, cwd="/").returncode != 0:
            say("WARNING: ~/.claude.json migration failed; it goes to the quarantine")
    # Close the home to lead first: nothing below can then be created by it.
    if not a.no_root:
        os.fchown(hfd, 0, a.lead_gid)
    os.fchmod(hfd, 0o750)
    say("home %s is root:%d 0750" % (home, a.lead_gid))

    for name in sorted(os.listdir(hfd)):
        if name in KEEP:
            s = lstat(name, hfd)
            if not stat.S_ISDIR(s.st_mode):
                q.move(name, hfd)
        elif name in RC:
            if not rc_ok(lstat(name, hfd)):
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


if __name__ == "__main__":
    sys.exit(main())
