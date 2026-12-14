import json
import os
import subprocess
import sys
import tempfile
import unittest

GUARD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "lead-write-guard.py")


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = self.tmp.name

    def run_guard(self, payload, raw=None):
        stdin = raw if raw is not None else json.dumps(payload)
        return subprocess.run([sys.executable, "-I", GUARD], input=stdin,
                              capture_output=True, text=True,
                              env={"HOME": self.home, "PATH": os.environ.get("PATH", "")}).returncode

    def call(self, tool, **ti):
        return self.run_guard({"tool_name": tool, "tool_input": ti, "cwd": self.home})

    def allowed(self, tool, **ti):
        self.assertEqual(self.call(tool, **ti), 0, ti)

    def denied(self, tool, **ti):
        self.assertEqual(self.call(tool, **ti), 2, ti)

    def test_allowed_plain(self):
        for t in ("Write", "Edit", "MultiEdit"):
            self.allowed(t, file_path="/home/lead/tmp/a.txt")
            self.allowed(t, file_path="/home/lead/repos/r/src/x.py")
        self.allowed("NotebookEdit", notebook_path="/home/lead/tmp/n.ipynb")
        self.allowed("Edit", file_path="/tmp/a.txt", old_string="x", new_string="y")
        self.allowed("MultiEdit", file_path="/tmp/a.txt",
                     edits=[{"old_string": "a", "new_string": "b"}])

    def test_each_shape_denied(self):
        for t in ("Write", "Edit", "MultiEdit"):
            self.denied(t, file_path="/etc/passwd")
        self.denied("NotebookEdit", notebook_path="/etc/x.ipynb")
        self.denied("Write", file_path="/home/lead/.ssh/id")

    def test_second_path_field(self):
        self.denied("Write", file_path="/tmp/ok.txt", other_path="/etc/x")
        self.denied("Write", file_path="/tmp/ok.txt", paths=["/tmp/b", "/etc/x"])
        self.denied("Write", file_path="/tmp/ok.txt", filename="/etc/x")
        self.denied("NotebookEdit", notebook_path="/tmp/ok", file="/etc/x")
        self.allowed("Write", file_path="/tmp/ok.txt", file_paths=["/tmp/b", "/tmp/c"])

    def test_nested_path_key(self):
        self.denied("MultiEdit", file_path="/tmp/ok",
                    edits=[{"file_path": "/etc/x", "old_string": "a"}])
        self.denied("MultiEdit", file_path="/tmp/ok", edits=[{"a": {"path": "/tmp/q"}}])

    def test_fail_closed(self):
        for payload in (
            {"tool_name": "Write", "tool_input": "x"},
            {"tool_name": "Write", "tool_input": ["a"]},
            {"tool_name": "Write"},
            [1],
            {"tool_name": "Bash", "tool_input": {"file_path": "/tmp/a"}},
            {"tool_input": {"file_path": "/tmp/a"}},
            {"tool_name": "Write", "tool_input": {}},
            {"tool_name": "Write", "tool_input": {"content": "x"}},
            {"tool_name": "Write", "tool_input": {"file_path": ""}},
            {"tool_name": "Write", "tool_input": {"file_path": 5}},
            {"tool_name": "Write", "tool_input": {"file_path": ["/tmp/a", ""]}},
            {"tool_name": "Write", "tool_input": {"file_path": "/tmp/a", "paths": [1]}},
            {"tool_name": "Write", "tool_input": {"file_path": "/tmp/a", "x_path": None}},
            {"tool_name": "NotebookEdit", "tool_input": {"file_path": "/tmp/a"}},
        ):
            self.assertEqual(self.run_guard(payload), 2, payload)
        self.assertEqual(self.run_guard(None, raw="not json"), 2)

    def test_vcs_at_depth(self):
        for p in (self.home + "/tmp/x/.jj/repo/config.toml",
                  "/tmp/a/b/.git/hooks/pre-commit",
                  "/tmp/a/.GIT/config", "/tmp/a/.Jj/x", "/tmp/a/.git",
                  "/home/lead/tmp/.git/x", "~/tmp/.git/x",
                  "/tmp/a/.\uff27it/x", "/tmp/a/.git/../ok"):
            self.denied("Write", file_path=p)
        self.denied("NotebookEdit", notebook_path="/tmp/a/.git/n.ipynb")
        self.denied("Write", file_path=".git/config")
        self.allowed("Write", file_path="/tmp/a/.gitignore")
        self.allowed("Write", file_path="/tmp/a/x.git/y")

    def test_symlink_into_git(self):
        d = tempfile.mkdtemp(dir=self.home)
        os.makedirs(d + "/r/.git/hooks")
        os.symlink(d + "/r/.git", d + "/link")
        self.denied("Write", file_path=d + "/link/hooks/pre-commit")
        self.denied("Write", file_path=d + "/link/newfile")

    def test_existing_denies_kept(self):
        for p in ("/work/x", "/proc/x", "/home/lead/.claude/x", "/home/lead/CLAUDE.md",
                  "/tmp/.mcp.json", "/tmp/CLAUDE.local.md", "/tmp/.claude/settings.json",
                  "/home/lead/.bashrc", "/"):
            self.denied("Write", file_path=p)


if __name__ == "__main__":
    unittest.main()
