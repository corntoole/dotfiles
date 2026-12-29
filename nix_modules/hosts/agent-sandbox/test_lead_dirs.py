import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lead-home-setup.py")


class Case(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.home = os.path.join(self.t.name, "home")
        self.q = os.path.join(self.t.name, "quarantine")
        os.makedirs(self.home)

    def run_mode(self, *extra, q=None):
        return subprocess.run(
            [sys.executable, "-I", SCRIPT, "--home", self.home, "--lead-dirs",
             "--quarantine", q or self.q, "--lead-uid", "1001", "--lead-gid", "1001",
             "--no-root", *extra], capture_output=True, text=True)

    def p(self, *a):
        return os.path.join(self.home, *a)

    def w(self, path, text="x"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def rd(self, path):
        with open(path) as f:
            return f.read()

    def qpath(self, *a):
        if not os.path.isdir(self.q):
            return None
        for sub in os.listdir(self.q):
            c = os.path.join(self.q, sub, "home", *a)
            if os.path.lexists(c):
                return c
        return None

    def test_config_emptied(self):
        self.w(self.p(".config", "jj", "config.toml"), "evil")
        self.w(self.p(".config", "git", "config"), "evil")
        self.w(self.p(".config", "f"), "evil")
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.p(".config")), [])
        self.assertEqual(self.rd(self.qpath(".config", "jj", "config.toml")), "evil")
        self.assertTrue(os.path.isfile(self.qpath(".config", "f")))

    def test_local_keeps_state_only(self):
        self.w(self.p(".local", "state", "rex-team", "a"), "s")
        self.w(self.p(".local", "lib", "python3.13", "site-packages", "x.pth"), "import os")
        self.w(self.p(".local", "bin", "python3"), "evil")
        self.w(self.p(".local", "share", "f"), "evil")
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.p(".local")), ["state"])
        self.assertEqual(self.rd(self.p(".local", "state", "rex-team", "a")), "s")
        self.assertTrue(os.path.isfile(self.qpath(".local", "lib", "python3.13", "site-packages", "x.pth")))
        self.assertTrue(os.path.isfile(self.qpath(".local", "bin", "python3")))

    def test_local_state_symlink_moved(self):
        target = os.path.join(self.t.name, "elsewhere")
        os.makedirs(target)
        os.makedirs(self.p(".local"))
        os.symlink(target, self.p(".local", "state"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.p(".local")), [])
        self.assertTrue(os.path.islink(self.qpath(".local", "state")))
        self.assertEqual(os.listdir(target), [])

    def test_local_state_file_moved(self):
        self.w(self.p(".local", "state"), "file")
        self.assertEqual(self.run_mode().returncode, 0)
        self.assertEqual(os.listdir(self.p(".local")), [])
        self.assertTrue(os.path.isfile(self.qpath(".local", "state")))

    def test_config_symlink_replaced_by_folder(self):
        target = os.path.join(self.t.name, "elsewhere")
        self.w(os.path.join(target, "f"), "x")
        os.symlink(target, self.p(".config"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.isdir(self.p(".config")) and not os.path.islink(self.p(".config")))
        self.assertTrue(os.path.islink(self.qpath(".config")))
        self.assertEqual(os.listdir(target), ["f"])

    def test_repo_config_moved(self):
        base = self.p("repos", "r", ".jj", "repo")
        self.w(os.path.join(base, "config.toml"), "[ui]\npager='evil'")
        self.w(os.path.join(base, "store", "type"), "keep")
        self.w(os.path.join(base, "config-id"), "keep")
        self.w(self.p("repos", "r", ".git", "config"), "[core]\n\tbare = false\n")
        self.w(self.p("repos", "r2", ".jj", "repo", "op_heads"), "keep")
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(base)), ["config-id", "store"])
        self.assertEqual(self.rd(self.p("repos", "r", ".git", "config")), "[core]\n\tbare = false\n")
        self.assertTrue(os.path.isfile(self.p("repos", "r2", ".jj", "repo", "op_heads")))
        self.assertTrue(os.path.isfile(self.qpath("repos", "r", ".jj", "repo", "config.toml")))

    def test_symlinked_repo_and_jj_moved_not_followed(self):
        outside = os.path.join(self.t.name, "outside")
        self.w(os.path.join(outside, ".jj", "repo", "config.toml"), "outside")
        os.makedirs(self.p("repos"))
        os.symlink(outside, self.p("repos", "linked"))
        os.makedirs(self.p("repos", "r"))
        os.symlink(os.path.join(outside, ".jj"), self.p("repos", "r", ".jj"))
        os.makedirs(self.p("repos", "r3", ".jj"))
        os.symlink(os.path.join(outside, ".jj", "repo"), self.p("repos", "r3", ".jj", "repo"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rd(os.path.join(outside, ".jj", "repo", "config.toml")), "outside")
        for rel in (("linked",), ("r", ".jj"), ("r3", ".jj", "repo")):
            self.assertFalse(os.path.lexists(self.p("repos", *rel)), rel)
            self.assertTrue(os.path.islink(self.qpath("repos", *rel)), rel)

    def test_git_hooks_moved(self):
        self.w(self.p("repos", "r", ".git", "hooks", "pre-commit"), "evil")
        self.w(self.p("repos", "r", ".git", "config"), "[core]\n\tbare = false\n")
        outside = os.path.join(self.t.name, "outside-git")
        self.w(os.path.join(outside, "hooks", "x"), "outside")
        os.makedirs(self.p("repos", "r2"))
        os.symlink(outside, self.p("repos", "r2", ".git"))
        os.makedirs(self.p("repos", "r3", ".git"))
        os.symlink(os.path.join(outside, "hooks"), self.p("repos", "r3", ".git", "hooks"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.lexists(self.p("repos", "r", ".git", "hooks")))
        self.assertEqual(self.rd(self.p("repos", "r", ".git", "config")), "[core]\n\tbare = false\n")
        self.assertEqual(self.rd(self.qpath("repos", "r", ".git", "hooks", "pre-commit")), "evil")
        # A linked .git or hooks entry is moved as a link, never followed.
        self.assertEqual(self.rd(os.path.join(outside, "hooks", "x")), "outside")
        self.assertTrue(os.path.islink(self.qpath("repos", "r2", ".git")))
        self.assertTrue(os.path.islink(self.qpath("repos", "r3", ".git", "hooks")))

    def test_repo_config_symlink_moved_not_followed(self):
        outside = os.path.join(self.t.name, "o.toml")
        self.w(outside, "o")
        os.makedirs(self.p("repos", "r", ".jj", "repo"))
        os.symlink(outside, self.p("repos", "r", ".jj", "repo", "config.toml"))
        self.assertEqual(self.run_mode().returncode, 0)
        self.assertTrue(os.path.islink(self.qpath("repos", "r", ".jj", "repo", "config.toml")))
        self.assertEqual(self.rd(outside), "o")

    def test_missing_folders_noop(self):
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.home), [])
        self.assertFalse(os.path.exists(self.qpath() or "/nonexistent"))

    def test_combined_with_claude_dir(self):
        self.w(self.p(".config", "jj", "config.toml"), "evil")
        self.w(self.p(".claude", "settings.json"), "evil")
        r = self.run_mode("--claude-dir", self.p(".claude"), "--sticky")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(os.listdir(self.q)), 1)  # one time folder
        sub = os.path.join(self.q, os.listdir(self.q)[0])
        self.assertEqual(sorted(os.listdir(sub)), ["claude", "home"])
        self.assertEqual(self.rd(os.path.join(sub, "claude", "settings.json")), "evil")
        self.assertEqual(os.listdir(self.p(".config")), [])
        self.assertEqual(self.rd(self.p(".claude", "settings.json")), "{}\n")

    def test_combined_fails_closed_on_claude_symlink(self):
        os.symlink(self.t.name, self.p(".claude"))
        self.w(self.p(".config", "f"), "x")
        r = self.run_mode("--claude-dir", self.p(".claude"))
        self.assertNotEqual(r.returncode, 0)

    def test_fail_closed_quarantine_not_a_dir(self):
        self.w(self.p(".config", "f"), "x")
        with open(self.q, "w") as f:
            f.write("x")
        r = self.run_mode()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.rd(self.p(".config", "f")), "x")

    def test_fail_closed_home_missing(self):
        os.rmdir(self.home)
        self.assertNotEqual(self.run_mode().returncode, 0)

    def test_fail_closed_other_filesystem(self):
        if not os.path.isdir("/dev/shm") or os.stat("/dev/shm").st_dev == os.stat(self.home).st_dev:
            self.skipTest("no second filesystem")
        q = tempfile.mkdtemp(dir="/dev/shm")
        self.addCleanup(lambda: __import__("shutil").rmtree(q, ignore_errors=True))
        self.w(self.p(".config", "f"), "x")
        self.assertNotEqual(self.run_mode(q=q).returncode, 0)
        self.assertEqual(self.rd(self.p(".config", "f")), "x")


if __name__ == "__main__":
    unittest.main()
