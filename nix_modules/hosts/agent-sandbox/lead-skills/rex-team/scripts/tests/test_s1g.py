"""C5: review C4 fixes in vm-lead mode (autostart, vm_run log, export staging,
judge route, sensitive paths, safe result read)."""

import contextlib
import io
import json
import os
import re
import shlex
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import rex_claude  # noqa: E402
import sandbox  # noqa: E402
import vm_workspace  # noqa: E402
import worker_result  # noqa: E402
from test_s1f import BLOCK, SESSION, FakeRex, VmLeadBase  # noqa: E402


class LogSwapRex(FakeRex):
    """Agent replaces the vm_run log with a symlink, a FIFO or a hard link."""

    def __init__(self, how, target, **kw):
        super().__init__(sessions=[], **kw)
        self.how, self.target = how, target

    def __call__(self, argv, **kwargs):
        argv_s = [str(a) for a in argv]
        if argv_s[1:2] == ["run"]:
            log = shlex.split(re.search(r"\) > (.*) 2>&1$", argv_s[-1]).group(1))[0]
            os.unlink(log)
            if self.how == "symlink":
                os.symlink(self.target, log)
            elif self.how == "fifo":
                os.mkfifo(log)
            elif self.how == "hardlink":
                os.link(self.target, log)
            self.calls.append(argv_s)
            return types.SimpleNamespace(returncode=0, stdout=json.dumps({"block_ids": ["block:r"]}), stderr="")
        return super().__call__(argv, **kwargs)


class AutostartTests(VmLeadBase):
    def test_require_sets_autostart_off(self):
        os.environ.pop("REX_AUTOSTART", None)
        sandbox.require_vm_rex()
        self.assertEqual(os.environ["REX_AUTOSTART"], "false")

    def test_require_needs_rex_server(self):
        os.environ.pop("REX_SERVER")
        with self.assertRaises(sandbox.RexError):
            sandbox.require_vm_rex()

    def test_vm_run_refuses_without_rex_server(self):
        os.environ.pop("REX_SERVER")
        with self.assertRaises(sandbox.RexError):
            sandbox.vm_run("rex", "true", runner=FakeRex())


class VmRunLogTests(VmLeadBase):
    def setUp(self):
        super().setUp()
        self.secret = self.root / "secret-key"  # same fs, so a hard link is possible in the test
        self.secret.write_text("PRIVATE KEY\n")

    def run_swap(self, how):
        fake = LogSwapRex(how, self.secret)
        code, output = sandbox.vm_run("rex", "true", "/work", runner=fake)
        self.assertNotIn("PRIVATE KEY", output)
        return output

    def test_symlink_log_not_followed(self):
        self.assertIn("not readable", self.run_swap("symlink"))

    def test_fifo_log_refused(self):
        self.assertIn("refused", self.run_swap("fifo"))

    def test_hardlink_log_refused(self):
        self.assertIn("refused", self.run_swap("hardlink"))
        self.assertEqual(self.secret.read_text(), "PRIVATE KEY\n")

    def test_symlinked_runs_dir_refused(self):
        elsewhere = self.tmp_path / "elsewhere"
        elsewhere.mkdir()
        os.symlink(elsewhere, self.root / ".runs")
        with self.assertRaises(OSError):
            sandbox.vm_run("rex", "true", runner=FakeRex())
        self.assertEqual(list(elsewhere.iterdir()), [])


class ExportStagingTests(VmLeadBase):
    def test_export_stages_inside_root_when_parent_is_read_only(self):
        src = self.tmp_path / "src"
        src.mkdir()
        (src / "a.txt").write_text("a\n")
        os.chmod(self.tmp_path, 0o555)
        self.addCleanup(os.chmod, self.tmp_path, 0o755)
        with mock.patch.object(vm_workspace, "list_tracked", lambda s: ["a.txt"]):
            out = vm_workspace.export(src, "ws1")
        self.assertEqual((self.root / "ws1" / "a.txt").read_text(), "a\n")
        self.assertEqual(out["vm"], str(self.root / "ws1"))
        self.assertFalse([p for p in self.root.iterdir() if p.name.startswith(".rex-team-staging-")])


class ExportSwapTests(VmLeadBase):
    """Review C5 B1: agent swaps the staging dir for a symlink before rename."""

    def test_swapped_staging_does_not_chmod_target(self):
        src = self.tmp_path / "src"
        src.mkdir()
        (src / "a.txt").write_text("a\n")
        victim = self.tmp_path / "lead-home"
        victim.mkdir(mode=0o700)
        os.chmod(victim, 0o700)

        def swap(staging, dest):
            os.rename(staging, str(staging) + ".real")
            os.symlink(victim, staging)

        with mock.patch.object(vm_workspace, "list_tracked", lambda s: ["a.txt"]), \
             mock.patch.object(vm_workspace, "_before_rename", swap):
            with self.assertRaises(vm_workspace.WorkspaceError):
                vm_workspace.export(src, "ws2")
        self.assertEqual(os.stat(victim).st_mode & 0o777, 0o700)
        self.assertEqual(list(victim.iterdir()), [])


class PrepareFdTests(VmLeadBase):
    def test_symlinked_runs_dir_refused(self):
        ws = self.root / "ws"
        ws.mkdir()
        elsewhere = self.tmp_path / "lead-state"
        elsewhere.mkdir()
        os.symlink(elsewhere, self.root / ".runs")
        with self.assertRaises(OSError):
            worker_result.prepare("s", ws, sandbox=True)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_prepare_files_and_modes(self):
        ws = self.root / "ws"
        ws.mkdir()
        out = worker_result.prepare("s", ws, sandbox=True)
        run_dir = Path(out["result_path"]).parent
        self.assertEqual(os.stat(run_dir).st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(run_dir / "worker_result.py").st_mode & 0o777, 0o700)
        self.assertEqual(os.stat(run_dir / "dispatch.json").st_mode & 0o777, 0o600)

    def test_parent_fd_closed_on_error(self):
        # Review C7 m7: .runs below the workspace is refused after the .runs
        # fd is open; that fd must be closed.
        before = set(os.listdir("/dev/fd"))
        with self.assertRaises(ValueError):
            worker_result.prepare("s", self.root, sandbox=True)
        self.assertEqual(set(os.listdir("/dev/fd")), before)


class PinnedPublishTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.run_dir = Path(self.td.name) / "judge-x-0123456789ab"
        self.run_dir.mkdir()
        self.result = self.run_dir / "result.md"

    def test_other_path_refused(self):
        other = Path(self.td.name) / "bash_profile"
        with mock.patch.dict(os.environ, {"WORKER_RESULT_PATH": str(self.result)}):
            with self.assertRaises(ValueError):
                worker_result.publish(str(other), "ready for review", "c", "k")
        self.assertFalse(other.exists())

    def test_pinned_path_used_without_result_arg(self):
        with mock.patch.dict(os.environ, {"WORKER_RESULT_PATH": str(self.result)}):
            worker_result.publish(None, "ready for review", "c", "k")
        self.assertEqual(worker_result.read_result(self.result)["state"], "ready for review")

    def test_symlinked_result_dir_refused(self):
        real = Path(self.td.name) / "real"
        real.mkdir()
        link = Path(self.td.name) / "judge-y-0123456789ab"
        os.symlink(real, link)
        with self.assertRaises(OSError):
            worker_result.publish(str(link / "result.md"), "ready for review", "c", "k")
        self.assertEqual(list(real.iterdir()), [])


class JudgePublishTests(unittest.TestCase):
    """Review C6 m2: as judge, publish refuses other paths even with no env."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)

    def test_judge_without_env_refused(self):
        target = Path(self.td.name) / "bash_profile"
        env = {k: v for k, v in os.environ.items() if k != "WORKER_RESULT_PATH"}
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(worker_result, "_is_judge", lambda: True):
            with self.assertRaises(ValueError):
                worker_result.publish(str(target), "ready for review", "c", "k")
        self.assertFalse(target.exists())

    def test_lead_uid_refused(self):
        # C11 S1: the managed allow rule for the judge publish command also
        # covers the lead; publish refuses uid 1001.
        target = Path(self.td.name) / "result.md"
        with mock.patch.object(worker_result.os, "getuid", lambda: 1001):
            with self.assertRaises(ValueError):
                worker_result.publish(str(target), "ready for review", "c", "k")
        self.assertFalse(target.exists())
        for uid, want in ((1001, True), (1002, False), (501, False), (0, False)):
            with mock.patch.object(worker_result.os, "getuid", lambda uid=uid: uid):
                self.assertIs(worker_result._is_lead(), want, uid)

    def test_is_judge_by_uid(self):
        # Review C7 m8: uid compare, no name lookup that can fail open.
        for uid, want in ((1002, True), (1001, False), (501, False), (0, False)):
            with mock.patch.object(worker_result.os, "getuid", lambda uid=uid: uid):
                self.assertIs(worker_result._is_judge(), want, uid)

    def test_judge_result_pattern(self):
        ok = "/var/lib/rex-judge/judge-c6-review-05247d77eabc/result.md"
        self.assertTrue(worker_result.JUDGE_RESULT_RE.match(ok))
        for bad in ("/var/lib/rex-judge/judge-x-05247d77eabc/../../../home/judge/.bashrc",
                    "/home/judge/.bash_profile", ok + ".x"):
            self.assertFalse(worker_result.JUDGE_RESULT_RE.match(bad), bad)


class SensitiveTests(unittest.TestCase):
    def test_sensitive_paths(self):
        got = vm_workspace.sensitive_paths([
            "src/a.py", ".claude/settings.json", "x/.mcp.json", "AGENTS.md", "flake.nix",
            "rex-team/scripts/sandbox.py", "docs/readme.md", "bin/nix-switch", "x/hooks/pre",
            ".agents/skills/rex-team/scripts/x.py", "a/.nvim.lua",
            ".zed/settings.json", "a/.idea/workspace.xml", ".helix/config.toml", "zed/x.py",
        ])
        self.assertEqual(got, sorted([".claude/settings.json", "x/.mcp.json", "AGENTS.md", "flake.nix",
                                      "rex-team/scripts/sandbox.py", "bin/nix-switch", "x/hooks/pre",
                                      ".agents/skills/rex-team/scripts/x.py", "a/.nvim.lua",
                                      ".zed/settings.json", "a/.idea/workspace.xml",
                                      ".helix/config.toml"]))

    def test_sensitive_case_and_unicode(self):
        # Review C8 M3: APFS ignores case and normalization.
        hits = [".Claude/settings.json", "CLAUDE.MD", "a/Claude.Local.md", ".VSCode/tasks.json",
                "x/.ENVRC", "Makefile", "sub/JUSTFILE", ".claude/ſettings.json",
                "Á/.cursor/rules", ".miſe/config.toml", "．claude/x"]
        for rel in hits:
            self.assertTrue(vm_workspace.is_sensitive(rel), rel)

    def test_sensitive_new_names(self):
        # Review C8 M3: other files that run code or steer an agent.
        for rel in (".exrc", "a/.nvimrc", ".env", ".env.local", "mise.local.toml", ".mise/tasks/x",
                    ".tool-versions", ".devcontainer/devcontainer.json", ".cursor/rules/x.mdc",
                    "a/.husky/pre-commit", ".pi/settings.json", "package.json", "a/.npmrc",
                    ".yarnrc.yml", ".cargo/config.toml", "GEMINI.md", ".codex/config.toml",
                    "a/b/bin/tool", "x/lead-transfer/y.py"):
            self.assertTrue(vm_workspace.is_sensitive(rel), rel)
        for rel in ("src/a.py", "docs/readme.md", "zed/x.py", "envrc.md", "a/claude.mdx",
                    "binary/x", "makefile.md"):
            self.assertFalse(vm_workspace.is_sensitive(rel), rel)


class ResultReadTests(unittest.TestCase):
    def test_symlinked_result_not_read(self):
        with tempfile.TemporaryDirectory() as td:
            real = Path(td) / "real.md"
            worker_result.publish(str(real), "ready for review", "c", "k")
            link = Path(td) / "result.md"
            os.symlink(real, link)
            self.assertIsNone(worker_result.read_result(link))
            self.assertEqual(worker_result.read_result(real)["state"], "ready for review")
            self.assertEqual(os.stat(real).st_mode & 0o777, 0o640)


class JudgeTests(VmLeadBase):
    def setUp(self):
        super().setUp()
        self.review = self.tmp_path / "review"
        self.results = self.tmp_path / "results"
        self.review.mkdir()
        self.results.mkdir()
        (self.review / "c5").mkdir()
        os.environ.update({"REX_TEAM_REVIEW_DIR": str(self.review),
                           "REX_TEAM_RESULT_DIR": str(self.results),
                           "REX_JUDGE_SERVER": "unix:///run/rex-judge-lead/judge.sock"})

    def test_prepare_judge(self):
        out = worker_result.prepare_judge("C5 Review!", self.review / "c5")
        run_dir = Path(out["run_dir"])
        self.assertEqual(run_dir.parent, self.results.resolve())
        self.assertRegex(run_dir.name, r"^judge-c5-review-[0-9a-f]{12}$")
        self.assertFalse(run_dir.exists())  # the judge pane creates it
        self.assertTrue(Path(out["dispatch_path"]).is_file())

    def test_prepare_judge_refuses_work_workspace(self):
        with self.assertRaises(ValueError):
            worker_result.prepare_judge("x", self.root)

    def run_main(self, *extra):
        prompt = self.tmp_path / "prompt.md"
        prompt.write_text("review it")
        out = worker_result.prepare_judge("c5", self.review / "c5")
        argv = ["rex_claude.py", "--workspace", str(self.review / "c5"), "--model", "opus",
                "--effort", "high", "--label", "judge", "--result", out["result_path"],
                "--prompt-file", str(prompt), "--judge", "--dry-run", *extra]
        buf = io.StringIO()
        with mock.patch.object(sys, "argv", argv), contextlib.redirect_stdout(buf):
            code = rex_claude.main()
        return code, buf.getvalue(), out

    def test_judge_pane_dry_run(self):
        publisher_dir = self.tmp_path / "etc-skill"
        publisher_dir.mkdir()
        with mock.patch.object(rex_claude, "DEFAULT_WORKER_RESULT", publisher_dir / "worker_result.py"), \
             mock.patch.object(Path, "home", lambda: self.tmp_path / "home"):
            code, stdout, out = self.run_main()
        self.assertEqual(code, 0)
        command = json.loads(stdout)
        self.assertEqual(command[1:4], ["-S", "unix:///run/rex-judge-lead/judge.sock", "split"])
        script = command[-1]
        self.assertIn(f"mkdir -m 2750 {out['run_dir']}", script)
        self.assertIn("/opt/claude-code/bin/claude -p --strict-mcp-config", script)
        self.assertIn("/run/current-system/sw/bin/mkdir -m 2750", script)
        self.assertIn("Bash(/run/current-system/sw/bin/python3 -I ", script)
        self.assertIn(f"WORKER_RESULT_PATH={out['result_path']}", script)
        # Review C7 M1/m1: fixed PATH and no auto memory for the judge Claude.
        self.assertIn(" PATH=/run/wrappers/bin:/run/current-system/sw/bin:/opt/orbstack-guest/bin ", script)
        self.assertIn(" CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 /opt/claude-code/bin/claude -p", script)
        # Review C8 m2: the pane starts from an empty environment.
        self.assertEqual(command[command.index("--") + 1:command.index("--") + 9],
                         ["/usr/bin/env", "-i", "HOME=/home/judge", "USER=judge", "LOGNAME=judge",
                          sandbox.VM_BASH, "--noprofile", "--norc"])
        self.assertIn("--allowedTools", script)
        self.assertNotIn("Edit", script.split("--allowedTools", 1)[1].split("--", 1)[0])

    def test_judge_refuses_skill_in_lead_home(self):
        with mock.patch.object(Path, "home", lambda: SCRIPTS.parent.parent):
            with self.assertRaises(SystemExit) as ctx, contextlib.redirect_stderr(io.StringIO()):
                self.run_main()
        self.assertEqual(ctx.exception.code, 2)

    def test_judge_refuses_result_in_work(self):
        errors = rex_claude.check_judge_paths(str(self.root / "judge-x-0123456789ab/result.md"),
                                              self.review / "c5", "/etc/x/worker_result.py")
        self.assertIn("--result", errors)


if __name__ == "__main__":
    unittest.main()
