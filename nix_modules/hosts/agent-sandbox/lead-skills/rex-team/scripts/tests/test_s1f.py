"""C3: vm-lead mode (the lead runs in the VM; panes run as agent)."""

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

os.environ.setdefault("REX_TEAM_STATE_DIR", tempfile.mkdtemp(prefix="rex-team-state-"))
os.environ.setdefault("REX_TEAM_SANDBOX_REASON", "unit tests")
SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import rex_claude
import rex_pi
import rex_readiness
import sandbox
import vm_run
import worker_result

SESSION = "session:s1"
BLOCK = "block:b1"


class FakeRex:
    """Records rex calls; answers ls/block ls/new/run/split/close."""

    def __init__(self, sessions=(), run_code=0, run_output=""):
        self.calls = []
        self.sessions = list(sessions)
        self.run_code = run_code
        self.run_output = run_output

    def __call__(self, argv, **kwargs):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        self.server = None
        if argv[1:2] == ["-S"]:
            self.server = argv[2]
            argv = [argv[0], *argv[3:]]
        sub = argv[1:3]
        out = ""
        code = 0
        if sub[0] == "ls":
            out = json.dumps({"sessions": self.sessions})
        elif sub == ["block", "ls"]:
            out = json.dumps({"blocks": [{"block_id": BLOCK, "placement": "placed"}]})
        elif sub[0] == "new":
            out = json.dumps({"session_id": SESSION, "initial_windows": [{"block_ids": [BLOCK]}]})
            self.sessions.append({"session_id": SESSION, "label": argv[2]})
        elif sub[0] == "run":
            wrapped = argv[-1]
            log = shlex.split(re.search(r"\) > (.*) 2>&1$", wrapped).group(1))[0]
            Path(log).write_text(self.run_output)
            out = json.dumps({"window_id": "w", "block_ids": ["block:run1"]}, indent=2) + "\n"
            code = self.run_code
        return types.SimpleNamespace(returncode=code, stdout=out, stderr="")


class VmLeadBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name).resolve()
        self.root = self.tmp_path / "work"
        self.root.mkdir()
        self.bin = self.tmp_path / "bin"
        self.bin.mkdir()
        shim = self.bin / "rex"
        shim.write_text("#!/bin/sh\nexit 0\n")
        shim.chmod(0o755)
        env = {"REX_TEAM_MODE": "vm-lead", "REX_TEAM_AGENT_WORK": str(self.root),
               "REX_SERVER": "unix:///run/rex-lead/lead.sock",
               "REX_TEAM_STATE_DIR": str(self.tmp_path / "state"),
               "PATH": f"{self.bin}:{os.environ.get('PATH', '')}"}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("REX_SESSION", "REX_BLOCK"):
            os.environ.pop(name, None)


class SandboxVmLeadTests(VmLeadBase):
    def test_mode_flag(self):
        self.assertTrue(sandbox.vm_lead())
        with mock.patch.dict(os.environ, {"REX_TEAM_MODE": "other"}):
            self.assertFalse(sandbox.vm_lead())

    def test_host_root_defaults_to_work(self):
        os.environ.pop("REX_TEAM_AGENT_WORK")
        self.assertEqual(sandbox.host_root(), Path("/work").resolve())
        self.assertEqual(sandbox.to_vm_path("/work/a"), "/work/a")

    def test_worker_argv_no_orb(self):
        self.assertEqual(sandbox.worker_argv(None, "/work/w", "exec pi"), [sandbox.VM_BASH, "-lc", "exec pi"])
        with mock.patch.dict(os.environ, {"REX_TEAM_MODE": ""}):
            self.assertEqual(sandbox.worker_argv("orb", "/work/w", "x")[:2], ["orb", "run"])

    def test_team_session_reuse(self):
        fake = FakeRex()
        self.assertEqual(sandbox.team_session("rex", fake), (SESSION, BLOCK))
        fake.calls.clear()
        self.assertEqual(sandbox.team_session("rex", fake), (SESSION, BLOCK))
        self.assertFalse(any(c[1] == "new" for c in fake.calls))

    def test_team_session_ignores_decoy_label(self):
        fake = FakeRex(sessions=[{"session_id": "session:decoy", "label": "rex-team"}])
        self.assertEqual(sandbox.team_session("rex", fake), (SESSION, BLOCK))
        self.assertTrue(any(c[1] == "new" for c in fake.calls))

    def test_team_session_create(self):
        fake = FakeRex()
        self.assertEqual(sandbox.team_session("rex", fake), (SESSION, BLOCK))
        new = [c for c in fake.calls if c[1] == "new"][0]
        self.assertEqual(new[2], "rex-team")

    def test_vm_run_output_and_close(self):
        fake = FakeRex(sessions=[{"session_id": SESSION, "label": "rex-team"}],
                       run_code=3, run_output="hello\n")
        code, output = sandbox.vm_run("rex", "echo hello", "/work/w", runner=fake)
        self.assertEqual((code, output), (3, "hello\n"))
        run = [c for c in fake.calls if c[1] == "run"][0]
        self.assertIn("--wait", run)
        self.assertEqual(run[run.index("-c") + 1], "/work/w")
        self.assertEqual(run[run.index("--") + 1:run.index("--") + 3], [sandbox.VM_BASH, "-lc"])
        self.assertIn(["rex", "block", "close", "-s", SESSION, "block:run1"], fake.calls)
        self.assertEqual(list((self.root / ".runs").iterdir()), [])  # log removed

    def test_vm_run_refused_outside_mode(self):
        with mock.patch.dict(os.environ, {"REX_TEAM_MODE": ""}):
            with self.assertRaises(sandbox.RexError):
                sandbox.vm_run("rex", "true")


def pi_args(ws, bin_dir, sandbox_flag=True):
    return types.SimpleNamespace(
        workspace=str(ws), model="radius/m x", thinking="low", session=None, anchor=None,
        label="pi-worker", split="right", ratio=50, pi=None, node=None,
        rex=str(bin_dir / "rex"), orb=None, sandbox=sandbox_flag, reason="unit tests",
    )


class RexPiVmLeadTests(VmLeadBase):
    def test_launch_without_orb(self):
        ws = self.root / "w"
        ws.mkdir()
        fake = FakeRex(sessions=[{"session_id": SESSION, "label": "rex-team"}])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(rex_pi.launch(pi_args(ws, self.bin), fake), 0)
        self.assertFalse(any("orb" in c[0] for c in fake.calls))
        run = [c for c in fake.calls if c[1] == "run"][0]
        self.assertIn("pi --version && node --version", run[-1])
        split = [c for c in fake.calls if c[1] == "split"][0]
        self.assertEqual(split[split.index("-s") + 1], SESSION)
        self.assertEqual(split[split.index("-b") + 1], BLOCK)
        self.assertEqual(split[split.index("--") + 1:],
                         [sandbox.VM_BASH, "-lc", "exec pi --model 'radius/m x' --thinking low"])
        report = json.loads(out.getvalue().strip().splitlines()[-1])
        self.assertTrue(report["vm_lead"])
        self.assertEqual(report["workspace_vm"], str(ws))

    def test_preflight_failure_no_split(self):
        ws = self.root / "w"
        ws.mkdir()
        fake = FakeRex(sessions=[{"session_id": SESSION, "label": "rex-team"}],
                       run_code=127, run_output="pi: not found\n")
        with self.assertRaises(rex_pi.LaunchError) as ctx:
            rex_pi.launch(pi_args(ws, self.bin), fake)
        self.assertIn("pi: not found", str(ctx.exception))
        self.assertFalse(any(c[1] == "split" for c in fake.calls))

    def test_no_sandbox_refused(self):
        ws = self.root / "w"
        ws.mkdir()
        with self.assertRaises(rex_pi.LaunchError):
            rex_pi.launch(pi_args(ws, self.bin, sandbox_flag=False), FakeRex())


class ReadinessVmLeadTests(VmLeadBase):
    def test_auth_check_via_rex_run(self):
        fake = FakeRex(sessions=[{"session_id": SESSION, "label": "rex-team"}],
                       run_output=json.dumps({"status": "ready", "provider": "radius"}))
        status, provider = rex_readiness.auth_check("pi", "radius/m", None, fake, None, "rex", SESSION)
        self.assertEqual((status, provider), ("ready", "radius"))
        run = [c for c in fake.calls if c[1] == "run"][0]
        self.assertIn("pi auth check --json --no-refresh --model radius/m", run[-1])

    def test_no_sandbox_refused(self):
        args = types.SimpleNamespace(sandbox=False, reason="x", pi=None, pane="b", smoke=False)
        with self.assertRaises(rex_readiness.ReadinessError):
            rex_readiness.reset_readiness(args, FakeRex())


class RexClaudeVmLeadTests(VmLeadBase):
    def prepare(self):
        ws = self.root / "w"
        ws.mkdir()
        return ws, worker_result.prepare("judge", ws, sandbox=True)

    def run_main(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", ["rex_claude.py", *argv]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = rex_claude.main()
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    def test_pane_runs_claude_as_agent_with_run_dir_publisher(self):
        ws, dispatch = self.prepare()
        prompt = self.tmp_path / "p.txt"
        prompt.write_text("review it")
        code, out, _ = self.run_main([
            "--workspace", str(ws), "--model", "opus", "--effort", "high", "--label", "judge",
            "--result", dispatch["result_path"], "--prompt-file", str(prompt), "--read-only",
            "--dry-run", "--rex", str(self.bin / "rex"),
        ])
        self.assertEqual(code, 0)
        command = json.loads(out)
        pane = command[command.index("--") + 1:]
        self.assertEqual(pane[:2], [sandbox.VM_BASH, "-lc"])
        inner = shlex.split(pane[2])
        self.assertEqual(inner[0], "/usr/bin/env")
        self.assertEqual(inner[2], "claude")
        self.assertIn("--setting-sources", inner)
        settings = json.loads(inner[inner.index("--settings") + 1])
        publisher = Path(dispatch["result_path"]).parent / "worker_result.py"
        self.assertIn(f"Bash(python3 -I {publisher.resolve()} publish:*)", settings["permissions"]["allow"])
        self.assertEqual(inner[-1], "review it")

    def test_result_outside_work_refused(self):
        ws = self.root / "w"
        ws.mkdir()
        prompt = self.tmp_path / "p.txt"
        prompt.write_text("x")
        code, _, err = self.run_main([
            "--workspace", str(ws), "--model", "m", "--effort", "e", "--label", "j",
            "--result", str(self.tmp_path / "elsewhere/result.md"), "--prompt-file", str(prompt),
            "--dry-run", "--rex", str(self.bin / "rex"),
        ])
        self.assertEqual(code, 2)
        self.assertIn("must be under", err)


class VmRunCliTests(VmLeadBase):
    def test_cwd_must_be_under_work(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                vm_run.main(["--cwd", "/home/lead", "--", "true"])
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                vm_run.main(["--cwd", "/work/../home", "--", "true"])

    def test_runs_through_rex(self):
        captured = {}

        def fake_vm_run(rex, command_str, cwd, timeout):
            captured.update(command=command_str, cwd=cwd)
            return 4, "out"

        with mock.patch.object(sandbox, "vm_run", fake_vm_run), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = vm_run.main(["--cwd", "/work/x", "--", "python3", "-m", "unittest", "a b"])
        self.assertEqual(code, 4)
        self.assertEqual(captured, {"command": "python3 -m unittest 'a b'", "cwd": "/work/x"})
        self.assertEqual(out.getvalue(), "out\n")


if __name__ == "__main__":
    unittest.main()
