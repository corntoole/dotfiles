import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

# Keep opt-out records out of the real state directory.
os.environ.setdefault("REX_TEAM_STATE_DIR", tempfile.mkdtemp(prefix="rex-team-state-"))
os.environ.setdefault("REX_TEAM_SANDBOX_REASON", "unit tests")
SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import rex_pi
import rex_readiness
import sandbox
import worker_result


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name).resolve()
        self.root = self.tmp_path / "agent-work"
        self.root.mkdir()
        patcher = mock.patch.dict(
            os.environ, {"REX_TEAM_AGENT_WORK": str(self.root)}
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bin = self.tmp_path / "bin"
        self.bin.mkdir()
        for name in ("rex", "orb"):
            shim = self.bin / name
            shim.write_text("#!/bin/sh\nexit 0\n")
            shim.chmod(0o755)


class SandboxModuleTests(Base):
    def test_to_vm_path_inside(self):
        ws = self.root / "proj" / "x"
        ws.mkdir(parents=True)
        self.assertEqual(sandbox.to_vm_path(ws), "/work/proj/x")
        self.assertEqual(sandbox.to_vm_path(self.root), "/work")

    def test_to_vm_path_outside(self):
        with self.assertRaises(ValueError):
            sandbox.to_vm_path(self.tmp_path)
        sibling = self.tmp_path / "agent-work-evil"
        sibling.mkdir()
        with self.assertRaises(ValueError):
            sandbox.to_vm_path(sibling)

    def test_env_override(self):
        other = self.tmp_path / "other"
        other.mkdir()
        with mock.patch.dict(os.environ, {"REX_TEAM_AGENT_WORK": str(other)}):
            self.assertEqual(sandbox.to_vm_path(other / "a"), "/work/a")

    def test_orb_argv(self):
        self.assertEqual(
            sandbox.orb_argv("/o/orb", "/work/a", "echo hi"),
            ["/o/orb", "run", "-m", "agent-sandbox", "-u", "agent",
             "-w", "/work/a", "bash", "-lc", "echo hi"],
        )

    def test_sandbox_enabled(self):
        env = {k: v for k, v in os.environ.items() if k != "REX_TEAM_SANDBOX"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertTrue(sandbox.sandbox_enabled(None))
            self.assertTrue(sandbox.sandbox_enabled(True))
            self.assertFalse(sandbox.sandbox_enabled(False))
        for value in ("off", "0", "false", "OFF"):
            with mock.patch.dict(os.environ, {"REX_TEAM_SANDBOX": value}):
                self.assertFalse(sandbox.sandbox_enabled(None))
                self.assertTrue(sandbox.sandbox_enabled(True))
        with mock.patch.dict(os.environ, {"REX_TEAM_SANDBOX": "on"}):
            self.assertTrue(sandbox.sandbox_enabled(None))
            self.assertFalse(sandbox.sandbox_enabled(False))


def pi_args(workspace, bin_dir, sandbox_flag):
    return types.SimpleNamespace(
        workspace=str(workspace), model="radius/m x", thinking="low",
        session="sess", anchor="block:1", label="w", split="right", ratio=50,
        pi=None, node=None, rex=str(bin_dir / "rex"), orb=str(bin_dir / "orb"),
        sandbox=sandbox_flag,
    )


class RexPiSandboxTests(Base):
    def run_launch(self, args, returncode=0):
        calls = []

        def runner(command, **kwargs):
            calls.append(command)
            code = returncode if "--version" in " ".join(map(str, command)) else 0
            return types.SimpleNamespace(returncode=code, stdout="", stderr="boom")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = rex_pi.launch(args, runner)
            except rex_pi.LaunchError as error:
                return calls, out.getvalue(), err.getvalue(), error
        return calls, out.getvalue(), err.getvalue(), code

    def test_sandbox_argv(self):
        ws = self.root / "w"
        ws.mkdir()
        calls, out, err, code = self.run_launch(pi_args(ws, self.bin, True))
        self.assertEqual(code, 0)
        orb = str(self.bin / "orb")
        self.assertEqual(
            calls[0], sandbox.orb_argv(orb, "/work/w", "pi --version && node --version")
        )
        split = calls[1]
        self.assertTrue(split[0].endswith("rex"))
        self.assertEqual(split[split.index("--shell=none") + 1], "--")
        self.assertEqual(
            split[split.index("--") + 1:],
            sandbox.orb_argv(
                orb, "/work/w", "exec pi --model 'radius/m x' --thinking low"
            ),
        )
        report = json.loads(out.strip().splitlines()[-1])
        self.assertEqual(
            {k: report[k] for k in ("sandbox", "machine", "workspace_vm", "vm_lead")},
            {"sandbox": True, "machine": "agent-sandbox", "workspace_vm": "/work/w", "vm_lead": False},
        )
        self.assertNotIn("sandbox OFF", err)

    def test_outside_root_refused_without_launch(self):
        ws = self.tmp_path / "elsewhere"
        ws.mkdir()
        calls, out, err, result = self.run_launch(pi_args(ws, self.bin, True))
        self.assertIsInstance(result, rex_pi.LaunchError)
        self.assertEqual(calls, [])

    def test_preflight_failure_no_layout_change(self):
        ws = self.root / "w"
        ws.mkdir()
        calls, out, err, result = self.run_launch(pi_args(ws, self.bin, True), returncode=1)
        self.assertIsInstance(result, rex_pi.LaunchError)
        self.assertEqual(len(calls), 1)  # only the preflight ran

    def test_host_mode_warns(self):
        ws = self.tmp_path / "hostws"
        ws.mkdir()
        for name in ("pi", "node"):
            shim = self.bin / name
            shim.write_text("#!/bin/sh\nexit 0\n")
            shim.chmod(0o755)
        args = pi_args(ws, self.bin, False)
        args.pi = str(self.bin / "pi")
        args.node = str(self.bin / "node")
        calls, out, err, code = self.run_launch(args)
        self.assertEqual(code, 0)
        self.assertIn("sandbox OFF for this pane (opt-out)", err)
        self.assertEqual(json.loads(out.strip().splitlines()[-1])["sandbox"], False)
        self.assertTrue(calls[-1][calls[-1].index("--") + 1].endswith("env"))


class WorkerResultSandboxTests(Base):
    def test_prepare_sandbox(self):
        ws = self.root / "ws"
        ws.mkdir()
        out = worker_result.prepare("s1", ws, sandbox=True)
        runs = self.root / ".runs"
        self.assertTrue(runs.is_dir())
        run_dir = Path(out["result_path"]).parent
        self.assertEqual(run_dir.parent, runs.resolve())
        script = run_dir / "worker_result.py"
        self.assertEqual(script.read_text(), Path(worker_result.__file__).read_text())
        self.assertEqual(out["result_path_vm"], f"/work/.runs/{run_dir.name}/result.md")
        self.assertEqual(
            out["publish_script_vm"], f"/work/.runs/{run_dir.name}/worker_result.py"
        )
        self.assertTrue(out["sandbox"])
        dispatch = json.loads(Path(out["dispatch_path"]).read_text())
        for key in ("sandbox", "result_path_vm", "publish_script_vm"):
            self.assertEqual(dispatch[key], out[key])

    def test_prepare_sandbox_rejects_outside_runs_dir(self):
        ws = self.root / "ws"
        ws.mkdir()
        with self.assertRaises(ValueError):
            worker_result.prepare("s1", ws, self.tmp_path, sandbox=True)

    def test_prepare_host_unchanged(self):
        ws = self.tmp_path / "ws"
        ws.mkdir()
        out = worker_result.prepare("s1", ws, self.tmp_path)
        self.assertFalse(out["sandbox"])
        self.assertNotIn("result_path_vm", out)
        self.assertFalse((Path(out["result_path"]).parent / "worker_result.py").exists())

    def test_copied_script_is_standalone(self):
        ws = self.root / "ws"
        ws.mkdir()
        out = worker_result.prepare("s1", ws, sandbox=True)
        script = Path(out["publish_script_vm"].replace("/work", str(self.root), 1))
        isolated = subprocess.run(
            [sys.executable, "-I", "-c",
             f"import importlib.util as u; s=u.spec_from_file_location('wr', {str(script)!r});"
             "m=u.module_from_spec(s); s.loader.exec_module(m); print('ok')"],
            capture_output=True, text=True, cwd=self.tmp_path,
        )
        self.assertEqual(isolated.stdout.strip(), "ok", isolated.stderr)


class ReadinessSandboxTests(Base):
    def make_args(self, sandbox_flag):
        return types.SimpleNamespace(
            pane="block:9", model="radius/m", thinking="low", provider="radius",
            session="sess", smoke=False, workspace=None, timeout=1,
            pi=None, rex=str(self.bin / "rex"), orb=str(self.bin / "orb"),
            sandbox=sandbox_flag,
        )

    def test_auth_argv_sandbox(self):
        seen = []

        def runner(command, **kwargs):
            seen.append(command)
            return types.SimpleNamespace(stdout='{"status": "ready", "provider": "radius"}')

        status, provider = rex_readiness.auth_check("pi", "m", "radius", runner, "/o/orb")
        self.assertEqual((status, provider), ("ready", "radius"))
        self.assertEqual(
            seen[0],
            sandbox.orb_argv(
                "/o/orb", "/work", "pi auth check --json --no-refresh --provider radius"
            ),
        )

    def test_zoom_order_and_finally(self):
        events = []

        def runner(command, **kwargs):
            events.append(command)
            if "zoom" in command:
                return types.SimpleNamespace(stdout="")
            if "bash" in command:  # orb auth check
                return types.SimpleNamespace(stdout='{"status": "ready", "provider": "radius"}')
            if "capture" in command:
                return types.SimpleNamespace(stdout="(radius) m • low\n")
            return types.SimpleNamespace(stdout="")

        result = rex_readiness.reset_readiness(self.make_args(True), runner)
        self.assertEqual(result["state"], "reset verified")
        kinds = [
            "auth" if "bash" in c else c[1] + (c[-1] if c[1] == "zoom" else "")
            for c in events
            if c[1:3] != ["block", "inspect"]  # zoom-state read, added in S1c
        ]
        self.assertEqual(kinds[0], "auth")
        self.assertEqual(kinds[1], "zoom--on")
        self.assertEqual(kinds[-1], "zoom--off")
        self.assertNotIn("zoom--on", kinds[2:])
        self.assertIn("capture", kinds)
        self.assertNotIn("focus", " ".join(map(str, events)))

    def test_unzoom_when_verification_fails(self):
        events = []

        def runner(command, **kwargs):
            events.append(command)
            if "bash" in command:
                return types.SimpleNamespace(stdout='{"status": "ready", "provider": "radius"}')
            return types.SimpleNamespace(stdout="nothing useful\n")

        with mock.patch.object(rex_readiness.time, "sleep"), mock.patch.object(
            rex_readiness.time, "monotonic", side_effect=[0, 0, 100, 100, 100]
        ):
            with self.assertRaises(rex_readiness.ReadinessError):
                rex_readiness.reset_readiness(self.make_args(True), runner)
        self.assertEqual(events[-1][1:2], ["zoom"])
        self.assertEqual(events[-1][-1], "--off")


if __name__ == "__main__":
    unittest.main()
