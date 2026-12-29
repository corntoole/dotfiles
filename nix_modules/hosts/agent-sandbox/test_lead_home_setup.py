import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lead-home-setup.py")
KEEP = [".claude", ".claude-tmp", ".lead-outbox", "repos", "patches", "tmp",
        ".cache", ".config", ".local", ".optmem", ".ssh"]
RC = [".bashrc", ".bash_profile", ".profile", ".bash_login", ".zshrc",
      ".zprofile", ".zshenv"]


class Case(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.home = os.path.join(self.t.name, "home", "lead")
        self.q = os.path.join(self.t.name, "quarantine")
        os.makedirs(self.home)

    def run_setup(self):
        return subprocess.run(
            [sys.executable, "-I", SCRIPT, "--home", self.home, "--quarantine", self.q,
             "--lead-uid", "1001", "--lead-gid", "1001", "--no-root"],
            capture_output=True, text=True)

    def p(self, *a):
        return os.path.join(self.home, *a)

    def quarantined(self):
        out = {}
        if os.path.isdir(self.q):
            for sub in os.listdir(self.q):
                for n in os.listdir(os.path.join(self.q, sub)):
                    out[n] = os.path.join(self.q, sub, n)
        return out

    def test_unknown_entry_quarantined(self):
        with open(self.p(".bash_history"), "w") as f:
            f.write("secret")
        os.mkdir(self.p(".npm"))
        r = self.run_setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.lexists(self.p(".bash_history")))
        self.assertFalse(os.path.lexists(self.p(".npm")))
        qd = self.quarantined()
        self.assertEqual(open(qd[".bash_history"]).read(), "secret")
        self.assertTrue(os.path.isdir(qd[".npm"]))

    def test_symlink_rc_quarantined_not_followed(self):
        target = os.path.join(self.t.name, "target")
        with open(target, "w") as f:
            f.write("keep me")
        os.chmod(target, 0o640)
        mode = 0o640
        os.symlink(target, self.p(".bashrc"))
        r = self.run_setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(open(target).read(), "keep me")
        self.assertEqual(os.stat(target).st_mode & 0o777, mode)
        self.assertTrue(os.path.islink(self.quarantined()[".bashrc"]))
        st = os.lstat(self.p(".bashrc"))
        self.assertTrue(os.path.isfile(self.p(".bashrc")) and not os.path.islink(self.p(".bashrc")))
        self.assertEqual(st.st_size, 0)
        self.assertEqual(st.st_mode & 0o777, 0o444)

    def test_nonempty_rc_quarantined(self):
        with open(self.p(".zshrc"), "w") as f:
            f.write("evil")
        self.run_setup()
        self.assertEqual(open(self.quarantined()[".zshrc"]).read(), "evil")
        self.assertEqual(os.path.getsize(self.p(".zshrc")), 0)

    def test_keep_symlink_quarantined(self):
        target = os.path.join(self.t.name, "elsewhere")
        os.mkdir(target)
        os.symlink(target, self.p("repos"))
        r = self.run_setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.islink(self.quarantined()["repos"]))
        self.assertTrue(os.path.isdir(self.p("repos")) and not os.path.islink(self.p("repos")))
        self.assertEqual(os.listdir(target), [])

    def test_missing_made(self):
        r = self.run_setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in KEEP:
            self.assertTrue(os.path.isdir(self.p(n)) and not os.path.islink(self.p(n)), n)
            self.assertEqual(os.stat(self.p(n)).st_mode & 0o777, 0o700, n)
        for n in RC:
            st = os.lstat(self.p(n))
            self.assertTrue(os.path.isfile(self.p(n)), n)
            self.assertEqual((st.st_size, st.st_mode & 0o777), (0, 0o444), n)
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o750)
        self.assertEqual(self.quarantined(), {})

    def test_existing_keep_untouched_and_idempotent(self):
        os.mkdir(self.p("repos"))
        with open(self.p("repos", "f"), "w") as f:
            f.write("x")
        os.chmod(self.p("repos"), 0o755)
        self.run_setup()
        self.assertEqual(open(self.p("repos", "f")).read(), "x")
        self.assertEqual(os.stat(self.p("repos")).st_mode & 0o777, 0o755)
        r = self.run_setup()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.quarantined(), {})

    def test_claude_json_migrated(self):
        os.mkdir(self.p(".claude"))
        with open(self.p(".claude.json"), "w") as f:
            f.write("cfg")
        self.run_setup()
        self.assertEqual(open(self.p(".claude", ".claude.json")).read(), "cfg")
        self.assertFalse(os.path.lexists(self.p(".claude.json")))

    def test_claude_json_no_clobber(self):
        os.mkdir(self.p(".claude"))
        with open(self.p(".claude.json"), "w") as f:
            f.write("old")
        with open(self.p(".claude", ".claude.json"), "w") as f:
            f.write("new")
        self.run_setup()
        self.assertEqual(open(self.p(".claude", ".claude.json")).read(), "new")
        self.assertEqual(open(self.quarantined()[".claude.json"]).read(), "old")

    def test_home_closed_when_quarantine_open_fails(self):
        os.chmod(self.home, 0o777)
        self.q = os.path.join(self.t.name, "nope", "quarantine")
        r = self.run_setup()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o750)

    def test_home_closed_when_migration_fails(self):
        os.chmod(self.home, 0o777)
        os.mkdir(self.p(".claude"))
        with open(self.p(".claude.json"), "w") as f:
            f.write("cfg")
        # A quarantine on a file path fails the run; the home is closed first.
        with open(self.q, "w") as f:
            f.write("x")
        r = self.run_setup()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(os.stat(self.home).st_mode & 0o777, 0o750)

    def test_entry_gone_between_listdir_and_lstat(self):
        spec = importlib.util.spec_from_file_location("lhs", SCRIPT)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        real = os.listdir
        os.listdir = lambda fd: real(fd) + ["ghost", ".bashrc-ghost"]
        try:
            sys.argv = ["x", "--home", self.home, "--quarantine", self.q, "--no-root"]
            self.assertEqual(m.main(), 0)
        finally:
            os.listdir = real
        self.assertEqual(self.quarantined(), {})
        self.assertTrue(os.path.isdir(self.p(".claude")))

    def test_nothing_deleted(self):
        names = [".bash_history", ".npm-global", ".tmp.bak-1", ".claude.json"]
        for n in names:
            with open(self.p(n), "w") as f:
                f.write(n)
        os.symlink("/nonexistent", self.p(".profile"))
        self.run_setup()
        qd = self.quarantined()
        for n in names + [".profile"]:
            self.assertIn(n, qd)
            self.assertTrue(os.path.lexists(qd[n]))


def load():
    spec = importlib.util.spec_from_file_location("lhs", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


PLAIN = (b'[core]\n\trepositoryformatversion = 0\n\tbare = false\n'
         b'[remote "origin"]\n\turl = git@example.com:a/b.git\n'
         b'\tfetch = +refs/heads/*:refs/remotes/origin/*\n'
         b'[branch "main"]\n\tremote = origin\n\tmerge = refs/heads/main\n')


class GitConfig(unittest.TestCase):
    """The pure filter; writes no .git folder."""

    def setUp(self):
        self.clean = load().clean_git_config

    def test_plain_config_unchanged(self):
        self.assertEqual(self.clean(PLAIN), PLAIN)

    def test_program_keys_dropped(self):
        bad = (b'[core]\n\tfsmonitor = /x\n\tsshCommand = /x\n\tattributesFile = /x\n'
               b'\tworktree = /x\n'
               b'[filter "x"]\n\tclean = /x\n\tprocess = /x\n[diff]\n\texternal = /x\n'
               b'[diff "x"]\n\tcommand = /x\n\ttextconv = /x\n[include]\n\tpath = /x\n'
               b'[includeIf "gitdir:/"]\n\tpath = /x\n[gpg]\n\tprogram = /x\n'
               b'[alias]\n\tst = !/x\n[remote "o"]\n\tuploadpack = /x\n'
               b'\turl = ext::/x\n\tpushurl = -oProxyCommand=x\n'
               b'[branch "m"]\n\tremote = ext::/x\n')
        self.assertEqual(self.clean(bad), b"")

    def test_syntax_tricks_dropped(self):
        for bad in (b'[core] fsmonitor = /x\n', b'[core]\n\tbare = false \\\n',
                    b'[core]\n\tbare = "a\\n[filter]"\n', b'[filter.x]\n\turl = a\n',
                    b'[core "x"]\n\tbare = true\n', b'[remote]\n\turl = a\n'):
            self.assertEqual(self.clean(bad), b"", bad)

    def test_key_after_bad_header_dropped(self):
        self.assertEqual(self.clean(b'[core]\n[filter "x y"]\n\tbare = true\n'), b"")


class GitDirs(unittest.TestCase):
    """lead_dirs on the git folders of a repo."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.home = os.path.join(self.t.name, "home", "lead")
        self.q = os.path.join(self.t.name, "quarantine")
        os.makedirs(self.home)

    def put(self, rel, data):
        path = os.path.join(self.home, "repos", "r", rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return path

    def run_dirs(self):
        r = subprocess.run(
            [sys.executable, "-I", SCRIPT, "--home", self.home, "--quarantine", self.q,
             "--lead-dirs", "--no-root"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stderr

    def test_both_git_folders_cleaned(self):
        for g in (".git", ".jj/repo/store/git"):
            cfg = self.put(g + "/config", PLAIN + b'[filter "x"]\n\tclean = /x\n')
            gone = [self.put(g + "/" + n, b"x") for n in
                    ("info/attributes", "config.worktree", "commondir", "hooks/pre-commit")]
            keep = self.put(g + "/info/exclude", b"x")
            self.run_dirs()
            with open(cfg, "rb") as f:
                self.assertEqual(f.read(), PLAIN)
            for path in gone:
                self.assertFalse(os.path.lexists(path), path)
            self.assertTrue(os.path.exists(keep))

    def test_nested_repo_cleaned(self):
        cfg = self.put("a/b/.git/config", PLAIN + b'[filter "x"]\n\tclean = /x\n')
        self.run_dirs()
        with open(cfg, "rb") as f:
            self.assertEqual(f.read(), PLAIN)

    def test_links_and_git_files_moved(self):
        other = os.path.join(self.t.name, "other")
        os.makedirs(os.path.join(other, "git"))
        pointer = self.put("sub/.git", b"gitdir: /x\n")
        links = [self.put("x/keep", b"").replace("x/keep", n) for n in ("y/.git", "y/.jj")]
        os.makedirs(os.path.dirname(links[0]))
        links.append(os.path.join(self.home, "repos", "linked"))
        for link in links:
            os.symlink(other, link)
        intree = os.path.join(self.home, "repos", "r", "x", "file-link")
        os.symlink("keep", intree)
        self.run_dirs()
        for path in links + [pointer]:
            self.assertFalse(os.path.lexists(path), path)
        self.assertTrue(os.path.islink(intree))
        self.assertTrue(os.path.isdir(os.path.join(other, "git")))

    def test_deep_folder_moved_not_fatal(self):
        deep = os.path.join(self.home, "repos", *["d"] * 120)
        os.makedirs(deep)
        self.run_dirs()
        self.assertFalse(os.path.lexists(deep))

    def test_jj_git_target(self):
        for i, ok in enumerate((b"git", b"../../../.git\n")):
            path = self.put("ok%d/.jj/repo/store/git_target" % i, ok)
            self.run_dirs()
            self.assertTrue(os.path.exists(path), ok)
        for i, bad in enumerate((b"/tmp/evil", b"../../../../evil/.git", b"x" * 100)):
            path = self.put("bad%d/.jj/repo/store/git_target" % i, bad)
            self.run_dirs()
            self.assertFalse(os.path.lexists(path), bad)

    def test_plain_config_not_moved(self):
        self.put(".git/config", PLAIN)
        self.assertNotIn("quarantined", self.run_dirs())

    def test_config_link_not_followed(self):
        target = os.path.join(self.t.name, "target")
        with open(target, "wb") as f:
            f.write(PLAIN)
        cfg = self.put(".git/HEAD", b"x").replace("HEAD", "config")
        os.symlink(target, cfg)
        self.run_dirs()
        self.assertFalse(os.path.lexists(cfg))
        with open(target, "rb") as f:
            self.assertEqual(f.read(), PLAIN)


if __name__ == "__main__":
    unittest.main()
