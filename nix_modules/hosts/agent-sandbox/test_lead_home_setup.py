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


if __name__ == "__main__":
    unittest.main()
