import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Keep opt-out records out of the real state directory.
os.environ.setdefault("REX_TEAM_STATE_DIR", tempfile.mkdtemp(prefix="rex-team-state-"))
os.environ.setdefault("REX_TEAM_SANDBOX_REASON", "unit tests")
SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import worker_result
import rex_readiness
import rex_claude


class RunsDirTests(unittest.TestCase):
    def test_runs_dir_flag_and_env(self):
        with tempfile.TemporaryDirectory() as parent:
            workspace = Path(tempfile.mkdtemp())
            output = worker_result.prepare("slice-a", workspace, parent)
            self.assertEqual(output["runs_dir"], str(Path(parent).resolve()))
            run_dir = Path(output["result_path"]).parent
            self.assertEqual(run_dir.parent, Path(parent).resolve())
            self.assertEqual(stat.S_IMODE(run_dir.stat().st_mode), 0o700)
            dispatch = json.loads(Path(output["dispatch_path"]).read_text())
            self.assertEqual(dispatch["runs_dir"], str(Path(parent).resolve()))
            with mock.patch.dict(os.environ, {"REX_TEAM_RUNS_DIR": parent}):
                output2 = worker_result.prepare("slice-b", workspace)
            self.assertEqual(
                Path(output2["result_path"]).parent.parent, Path(parent).resolve()
            )

    def test_missing_runs_dir_raises(self):
        workspace = Path(tempfile.mkdtemp())
        with mock.patch.dict(os.environ, {"REX_TEAM_RUNS_DIR": "/nonexistent/nope"}):
            with self.assertRaises((ValueError, OSError)):
                worker_result.prepare("slice-c", workspace)


class StatusLineTests(unittest.TestCase):
    def test_provider_model_format(self):
        self.assertTrue(
            rex_readiness.status_matches(
                "(radius) claude-sonnet-5-5 • medium",
                "radius/claude-sonnet-5-5",
                "medium",
            )
        )

    def test_slash_model_format(self):
        self.assertTrue(
            rex_readiness.status_matches(
                "radius/claude-sonnet-5-5 • medium",
                "radius/claude-sonnet-5-5",
                "medium",
            )
        )

    def test_real_status_line_with_leading_text(self):
        line = "0.0%/1.0M (auto)      (radius) claude-sonnet-5-5 • medium"
        self.assertTrue(
            rex_readiness.status_matches(line, "radius/claude-sonnet-5-5", "medium")
        )
        self.assertFalse(
            rex_readiness.status_matches(line, "radius/glm-5.3-flash", "medium")
        )

    def test_bare_model_name_when_provider_hidden(self):
        line = "0.0%/1.0M (auto)                      glm-5.3-flash • low"
        self.assertTrue(rex_readiness.status_matches(line, "radius/glm-5.3-flash", "low"))
        self.assertFalse(rex_readiness.status_matches(line, "radius/5.3-flash", "low"))

    def test_provider_suffix_does_not_match(self):
        self.assertFalse(
            rex_readiness.status_matches(
                "(foo-radius) claude-sonnet-5-5 • medium",
                "radius/claude-sonnet-5-5",
                "medium",
            )
        )
        self.assertFalse(
            rex_readiness.status_matches(
                "foo-radius/claude-sonnet-5-5 • medium",
                "radius/claude-sonnet-5-5",
                "medium",
            )
        )

    def test_mismatch(self):
        self.assertFalse(
            rex_readiness.status_matches(
                "(radius) claude-sonnet-5-5 • medium",
                "radius/claude-sonnet-5-5",
                "high",
            )
        )
        self.assertFalse(
            rex_readiness.status_matches(
                "openai/gpt-5 • medium",
                "radius/claude-sonnet-5-5",
                "medium",
            )
        )


class RexClaudeDryRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bin = Path(self.tmp.name) / "bin"
        self.bin.mkdir()
        for name in ("rex", "claude"):
            shim = self.bin / name
            shim.write_text("#!/bin/sh\nexit 0\n")
            shim.chmod(0o755)
        self.env = mock.patch.dict(
            os.environ, {"PATH": f"{self.bin}:{os.environ.get('PATH', '')}"}
        )
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_dry_run_argv(self):
        tmp = Path(self.tmp.name)
        result = tmp / "run" / "result.md"
        result.parent.mkdir()
        prompt_file = tmp / "prompt.md"
        prompt_file.write_text("Do the slice.\n")
        stdout = tempfile.TemporaryFile("w+")
        stderr = tempfile.TemporaryFile("w+")
        # call through the module with argv patched instead
        argv = [
            "rex_claude.py",
            "--workspace", str(tmp),
            "--model", "claude-sonnet-5-5",
            "--effort", "medium",
            "--label", "judge",
            "--session", "sess",
            "--anchor", "block:1",
            "--result", str(result),
            "--prompt-file", str(prompt_file),
            "--read-only",
            "--dry-run",
        ]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.dict(os.environ, {"REX_SESSION": "", "REX_BLOCK": ""}), \
             mock.patch("sys.stdout", stdout), \
             mock.patch("sys.stderr", stderr):
            code = rex_claude.main()
        self.assertEqual(code, 0)
        stdout.seek(0)
        command = json.loads(stdout.read())
        self.assertTrue(command[0].endswith("rex"))
        self.assertEqual(command[1:3], ["split", "-s"])
        self.assertIn("--split", command)
        self.assertIn("--ratio", command)
        self.assertIn("--focus=false", command)
        self.assertIn("--json", command)
        self.assertIn("--shell=none", command)
        self.assertIn("--", command)
        dash = command.index("--")
        worker_argv = command[dash + 1:]
        self.assertEqual(worker_argv[0], "/usr/bin/env")
        self.assertTrue(worker_argv[1].startswith("GIT_CEILING_DIRECTORIES="))
        worker_argv = worker_argv[2:]
        self.assertTrue(worker_argv[0].endswith("claude"))
        self.assertEqual(worker_argv[1:3], ["--setting-sources", "user"])
        self.assertIn("--model", worker_argv)
        model_index = worker_argv.index("--model")
        self.assertEqual(worker_argv[model_index + 1], "claude-sonnet-5-5")
        self.assertIn("--effort", worker_argv)
        effort_index = worker_argv.index("--effort")
        self.assertEqual(worker_argv[effort_index + 1], "medium")
        self.assertIn("--settings", worker_argv)
        settings_index = worker_argv.index("--settings")
        settings = json.loads(worker_argv[settings_index + 1])
        self.assertEqual(
            settings["permissions"]["additionalDirectories"],
            [str(result.parent.resolve())],
        )
        self.assertIn(
            f"Bash(python3 -I {SCRIPTS / 'worker_result.py'} publish:*)",
            settings["permissions"]["allow"],
        )
        for allowed in rex_claude.READ_ONLY_ALLOW:
            self.assertIn(allowed, settings["permissions"]["allow"])
        self.assertIn("--", worker_argv)
        prompt_index = worker_argv.index("--", settings_index)
        self.assertEqual(worker_argv[prompt_index + 1], "Do the slice.\n")
        stderr.seek(0)
        self.assertEqual(stderr.read(), "")

    def test_dry_run_without_read_only(self):
        tmp = Path(self.tmp.name)
        result = tmp / "result.md"
        prompt_file = tmp / "prompt.md"
        prompt_file.write_text("p")
        argv = [
            "rex_claude.py",
            "--workspace", str(tmp),
            "--model", "m",
            "--effort", "low",
            "--label", "l",
            "--result", str(result),
            "--prompt-file", str(prompt_file),
            "--dry-run",
        ]
        stdout = tempfile.TemporaryFile("w+")
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.dict(os.environ, {"REX_SESSION": "s", "REX_BLOCK": "b"}), \
             mock.patch("sys.stdout", stdout):
            code = rex_claude.main()
        self.assertEqual(code, 0)
        stdout.seek(0)
        command = json.loads(stdout.read())
        settings = json.loads(command[command.index("--settings") + 1])
        self.assertNotIn("Bash(jj diff:*)", settings["permissions"]["allow"])


if __name__ == "__main__":
    unittest.main()


class RexClaudeArgvTest(unittest.TestCase):
    def test_host_worker_argv_isolated(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("rex_claude", SCRIPTS / "rex_claude.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        argv = mod.build_argv("claude", "m", "medium", {"a": 1}, "p", "/tmp/x/ws")
        self.assertEqual(argv[0], "/usr/bin/env")
        self.assertTrue(argv[1].startswith("GIT_CEILING_DIRECTORIES="))
        i = argv.index("--setting-sources")
        self.assertEqual(argv[i + 1], "user")
        self.assertEqual(argv[-2:], ["--", "p"])
