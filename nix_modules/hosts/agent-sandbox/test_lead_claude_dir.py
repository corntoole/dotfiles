import os
import stat
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lead-home-setup.py")
KEEP_FILES = [".claude.json", ".credentials.json", "history.jsonl", ".last-cleanup",
              ".storage-write.lock", ".oauth_refresh.lock", ".oauth_refresh.lock.owner",
              ".credentials.json.sealed"]
KEEP_DIRS = ["backups", "file-history", "paste-cache", "projects", "sessions",
             "state", "todos", "statsig", "tasks", "debug"]
PLACEHOLDER_DIRS = ["agents", "commands", "output-styles", "hooks", "rules"]


class Case(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.home = os.path.join(self.t.name, "home")
        self.cd = os.path.join(self.home, ".claude")
        self.q = os.path.join(self.t.name, "quarantine")
        os.makedirs(self.cd)

    def run_mode(self, *extra, cd=None, q=None):
        return subprocess.run(
            [sys.executable, "-I", SCRIPT, "--claude-dir", cd or self.cd,
             "--quarantine", q or self.q, "--lead-uid", "1001", "--lead-gid", "1001",
             "--no-root", *extra], capture_output=True, text=True)

    def p(self, *a):
        return os.path.join(self.cd, *a)

    def w(self, path, text="x"):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def rd(self, path):
        with open(path) as f:
            return f.read()

    def qpath(self, *a):
        """Path below <quarantine>/<time>/claude, or None."""
        if not os.path.isdir(self.q):
            return None
        for sub in os.listdir(self.q):
            c = os.path.join(self.q, sub, "claude", *a)
            if os.path.lexists(c):
                return c
        return None

    def qempty(self):
        return not os.path.isdir(self.q) or os.listdir(self.q) == []

    def test_keep_list_kept(self):
        for n in KEEP_FILES:
            self.w(self.p(n), n)
        for n in KEEP_DIRS:
            self.w(self.p(n, "f"), n)
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in KEEP_FILES:
            self.assertEqual(self.rd(self.p(n)), n)
            self.assertIsNone(self.qpath(n))
        for n in KEEP_DIRS:
            self.assertEqual(self.rd(self.p(n, "f")), n)
        self.assertEqual(stat.S_IMODE(os.stat(self.cd).st_mode), 0o700)

    def test_messages_on_stderr_and_escaped(self):
        self.w(self.p("x\x1b]52;c;QQ==\x07\ny"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertIn("\\x1b]52;c;QQ==\\x07\\ny", r.stderr)
        for c in ("\x1b", "\x07"):
            self.assertNotIn(c, r.stderr)
        for line in r.stderr.splitlines():
            self.assertTrue(line.startswith("lead-home-setup: "), line)

    def test_wrong_types_moved(self):
        os.mkdir(self.p(".claude.json"))
        self.w(self.p("projects"), "file")
        self.w(self.p(".storage-write.lock", "inner"))
        self.w(self.p("backups"), "file")
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in [".claude.json", "projects", ".storage-write.lock", "backups"]:
            self.assertFalse(os.path.lexists(self.p(n)), n)
            self.assertTrue(os.path.lexists(self.qpath(n)), n)

    def test_unknown_names_moved(self):
        names = ["settings.json", "settings.local.json", "CLAUDE.md", "keybindings.json",
                 "daemon.json", "stuff.txt"]
        for n in names:
            self.w(self.p(n), "evil " + n)
        folders = ["agents", "commands", "output-styles", "hooks", "rules", "plugins",
                   "session-env", "shell-snapshots", "jobs", "daemon", "rm-guard"]
        for n in folders:
            self.w(self.p(n, "x.sh"), "evil")
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in names:
            self.assertFalse(os.path.lexists(self.p(n)), n)
            self.assertEqual(self.rd(self.qpath(n)), "evil " + n)
        for n in folders:
            self.assertFalse(os.path.lexists(self.p(n)), n)
            self.assertEqual(self.rd(self.qpath(n, "x.sh")), "evil")

    def test_skills_replaced(self):
        self.w(self.p("skills", "evil", "SKILL.md"), "evil")
        os.symlink("/tmp", self.p("skills", "rex-team"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(self.p("skills"))), ["rex-team"])
        self.assertEqual(os.readlink(self.p("skills", "rex-team")), "/etc/lead/skills/rex-team")
        self.assertEqual(stat.S_IMODE(os.stat(self.p("skills")).st_mode), 0o755)
        self.assertEqual(os.readlink(self.qpath("skills", "rex-team")), "/tmp")
        self.assertTrue(os.path.isfile(self.qpath("skills", "evil", "SKILL.md")))

    def test_skills_made_when_missing(self):
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.readlink(self.p("skills", "rex-team")), "/etc/lead/skills/rex-team")

    def test_projects_cleaned(self):
        base = self.p("projects", "-work-x")
        for n in ["memory", "MEMORY.md", "CLAUDE.md", "claude.local.md", "Settings.json",
                  "settings.local.json", ".claude", "agents", "commands", "skills", "hooks"]:
            self.w(os.path.join(base, n, "f") if n in ("memory", ".claude") else os.path.join(base, n), n)
        self.w(os.path.join(base, "abc.jsonl"), "transcript")
        self.w(os.path.join(base, "abc", "tool-results", "r"), "res")
        self.w(self.p("projects", "-other", "t.jsonl"), "t")
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sorted(os.listdir(base)), ["abc", "abc.jsonl"])
        self.assertEqual(self.rd(os.path.join(base, "abc.jsonl")), "transcript")
        self.assertTrue(os.path.isfile(os.path.join(base, "abc", "tool-results", "r")))
        self.assertTrue(os.path.isfile(self.p("projects", "-other", "t.jsonl")))
        self.assertTrue(os.path.isfile(self.qpath("projects", "-work-x", "memory", "f")))
        self.assertEqual(self.rd(self.qpath("projects", "-work-x", "Settings.json")), "Settings.json")
        self.assertTrue(os.path.lexists(self.qpath("projects", "-work-x", "hooks")))

    def test_projects_symlink_dir_quarantined_not_followed(self):
        target = os.path.join(self.t.name, "elsewhere")
        self.w(os.path.join(target, "settings.json"), "keep")
        os.makedirs(self.p("projects"))
        os.symlink(target, self.p("projects", "-link"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rd(os.path.join(target, "settings.json")), "keep")
        self.assertTrue(os.path.islink(self.qpath("projects", "-link")))

    def test_projects_over_limit_all_quarantined(self):
        os.makedirs(self.p("projects", "a"))
        self.w(self.p("projects", "a", "t.jsonl"), "t")
        script = os.path.join(self.t.name, "run.py")
        with open(script, "w") as f:
            f.write("import importlib.util, sys\n"
                    "spec = importlib.util.spec_from_file_location('lhs', %r)\n"
                    "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                    "m.PROJECTS_MAX = 0\n"
                    "sys.argv = ['x'] + sys.argv[1:]\n"
                    "sys.exit(m.main())\n" % SCRIPT)
        r = subprocess.run([sys.executable, script, "--claude-dir", self.cd, "--quarantine", self.q,
                            "--no-root"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.lexists(self.p("projects")))
        self.assertTrue(os.path.isfile(self.qpath("projects", "a", "t.jsonl")))

    def test_symlinked_claude_dir_refused(self):
        real = os.path.join(self.t.name, "real")
        self.w(os.path.join(real, "settings.json"), "x")
        link = os.path.join(self.t.name, "link")
        os.symlink(real, link)
        r = self.run_mode(cd=link)
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.isfile(os.path.join(real, "settings.json")))
        self.assertEqual(os.listdir(real), ["settings.json"])
        self.assertTrue(self.qempty())

    def test_symlink_named_like_keep_entry_moved(self):
        target = os.path.join(self.t.name, "secret")
        self.w(target, "s")
        os.symlink(target, self.p(".credentials.json"))
        os.symlink(self.t.name, self.p("projects"))
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.islink(self.qpath(".credentials.json")))
        self.assertTrue(os.path.islink(self.qpath("projects")))
        self.assertFalse(os.path.lexists(self.p(".credentials.json")))
        self.assertEqual(self.rd(target), "s")

    def test_sticky(self):
        self.w(self.p("settings.json"), '{"evil":1}')
        self.w(self.p("agents", "a.md"), "evil")
        r = self.run_mode("--sticky")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(self.cd).st_mode), 0o1770)
        st = os.lstat(self.p("settings.json"))
        self.assertEqual((stat.S_IMODE(st.st_mode), self.rd(self.p("settings.json"))),
                         (0o444, "{}\n"))
        st = os.lstat(self.p("CLAUDE.md"))
        self.assertEqual((stat.S_IMODE(st.st_mode), st.st_size), (0o444, 0))
        for n in PLACEHOLDER_DIRS:
            self.assertEqual(stat.S_IMODE(os.lstat(self.p(n)).st_mode), 0o555, n)
            self.assertEqual(os.listdir(self.p(n)), [], n)
        self.assertEqual(self.rd(self.qpath("settings.json")), '{"evil":1}')
        self.assertTrue(os.path.isfile(self.qpath("agents", "a.md")))
        self.assertEqual(os.readlink(self.p("skills", "rex-team")), "/etc/lead/skills/rex-team")

    def test_non_sticky_has_no_placeholders(self):
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.cd), ["skills"])

    def test_sticky_then_non_sticky_removes_placeholders(self):
        self.run_mode("--sticky")
        # As a normal user a 0555 folder cannot change parent (root can);
        # make them movable for this --no-root test.
        os.chmod(self.cd, 0o700)
        for n in PLACEHOLDER_DIRS:
            os.chmod(self.p(n), 0o755)
        r = self.run_mode()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(self.cd), ["skills"])
        self.assertEqual(stat.S_IMODE(os.stat(self.cd).st_mode), 0o700)

    def test_sticky_idempotent(self):
        self.w(self.p(".credentials.json"), "c")
        self.assertEqual(self.run_mode("--sticky").returncode, 0)
        r = self.run_mode("--sticky")
        self.assertEqual(r.returncode, 0, r.stderr)
        names = sorted(os.listdir(self.cd))
        self.assertEqual(names, sorted([".credentials.json", "skills", "settings.json",
                                        "CLAUDE.md", *PLACEHOLDER_DIRS]))
        # Only the old skills folder of run 1 was moved; placeholders were kept.
        moved = set()
        for sub in os.listdir(self.q):
            moved.update(os.listdir(os.path.join(self.q, sub, "claude")))
        self.assertEqual(moved, {"skills"})
        self.assertEqual(self.rd(self.p("settings.json")), "{}\n")

    def test_sticky_fake_placeholders_moved(self):
        self.assertEqual(self.run_mode("--sticky").returncode, 0)
        os.chmod(self.cd, 0o700)
        os.unlink(self.p("settings.json"))
        self.w(self.p("settings.json"), "{ }\n")      # right size 3? no: 4 bytes
        os.chmod(self.p("settings.json"), 0o444)
        os.unlink(self.p("CLAUDE.md"))
        self.w(self.p("CLAUDE.md"), "")
        os.chmod(self.p("CLAUDE.md"), 0o644)          # wrong mode
        os.chmod(self.p("hooks"), 0o755)
        self.w(self.p("hooks", "h.sh"), "evil")       # not empty
        r = self.run_mode("--sticky")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.rd(self.qpath("settings.json")), "{ }\n")
        self.assertTrue(os.path.lexists(self.qpath("CLAUDE.md")))
        self.assertTrue(os.path.isfile(self.qpath("hooks", "h.sh")))
        self.assertEqual(self.rd(self.p("settings.json")), "{}\n")
        self.assertEqual(os.listdir(self.p("hooks")), [])

    def test_fail_closed_quarantine_not_a_dir(self):
        self.w(self.p("settings.json"), "evil")
        with open(self.q, "w") as f:
            f.write("file")
        r = self.run_mode()
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.rd(self.p("settings.json")), "evil")

    def test_fail_closed_quarantine_other_filesystem(self):
        if not os.path.isdir("/dev/shm") or os.stat("/dev/shm").st_dev == os.stat(self.cd).st_dev:
            self.skipTest("no second filesystem")
        q = tempfile.mkdtemp(dir="/dev/shm")
        self.addCleanup(lambda: __import__("shutil").rmtree(q, ignore_errors=True))
        self.w(self.p("settings.json"), "evil")
        r = self.run_mode(q=q)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.rd(self.p("settings.json")), "evil")

    def test_fail_closed_quarantine_parent_missing(self):
        self.w(self.p("settings.json"), "evil")
        r = self.run_mode(q=os.path.join(self.t.name, "nope", "q"))
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(os.path.isfile(self.p("settings.json")))


if __name__ == "__main__":
    unittest.main()
