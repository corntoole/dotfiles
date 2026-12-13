import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import rex_pi
import rex_readiness
import rexio
import sandbox
import vm_workspace
import worker_result


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name).resolve()
        self.root = self.tmp_path / "vm"
        self.root.mkdir()
        self.state = self.tmp_path / "state"
        patcher = mock.patch.dict(os.environ, {
            "REX_TEAM_AGENT_WORK": str(self.root),
            "REX_TEAM_STATE_DIR": str(self.state),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("REX_TEAM_SANDBOX", "REX_TEAM_SANDBOX_REASON", "REX_TEAM_RUNS_DIR"):
            os.environ.pop(name, None)
        self.bin = self.tmp_path / "bin"
        self.bin.mkdir()
        for name in ("rex", "orb", "pi", "node"):
            shim = self.bin / name
            shim.write_text("#!/bin/sh\nexit 0\n")
            shim.chmod(0o755)

    def log_lines(self):
        log = self.state / "sandbox-optout.log"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text().splitlines()]

    def quiet(self, function, *args, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                result = function(*args, **kwargs)
            except SystemExit as exit_:
                result = exit_.code
        return result, out.getvalue(), err.getvalue()


class DefaultRootTests(Base):
    def test_default_root(self):
        os.environ.pop("REX_TEAM_AGENT_WORK")
        self.assertEqual(sandbox.host_root(), (Path.home() / "agent-work" / "vm").resolve())
        self.assertFalse(hasattr(sandbox, "HOST_ROOT"))

    def test_env_override_and_fail_closed(self):
        self.assertEqual(sandbox.host_root(), self.root)
        with self.assertRaises(ValueError):
            sandbox.to_vm_path(self.tmp_path)
        self.assertEqual(sandbox.to_vm_path(self.root / "a"), "/work/a")


class ResolveModeTests(Base):
    def test_matrix(self):
        self.assertEqual(sandbox.resolve_mode(None), (True, None))
        self.assertEqual(sandbox.resolve_mode(False, " why "), (False, "why"))
        with self.assertRaises(sandbox.SandboxConfigError):
            sandbox.resolve_mode(False, "")
        os.environ["REX_TEAM_SANDBOX"] = "off"
        with self.assertRaises(sandbox.SandboxConfigError):
            sandbox.resolve_mode(None)
        os.environ["REX_TEAM_SANDBOX_REASON"] = "debugging"
        self.assertEqual(sandbox.resolve_mode(None), (False, "debugging"))

    def test_record_refuses_log_under_root(self):
        os.environ["REX_TEAM_STATE_DIR"] = str(self.root / "state")
        with self.assertRaises(sandbox.SandboxConfigError):
            sandbox.record_opt_out("x.py", "r", {})
        self.assertFalse((self.root / "state").exists())

    def test_record_line_and_modes(self):
        sandbox.record_opt_out("x.py", "because", {"k": 1})
        self.assertEqual(oct(self.state.stat().st_mode & 0o777), "0o700")
        (line,) = self.log_lines()
        self.assertEqual(line["script"], "x.py")
        self.assertEqual(line["reason"], "because")
        self.assertEqual(line["details"], {"k": 1})
        self.assertEqual(line["pid"], os.getpid())
        self.assertEqual(line["cwd"], os.getcwd())
        self.assertIn("time", line)


def launch_args(ws, bin_dir, **extra):
    base = dict(
        workspace=str(ws), model="m", thinking="low", session="s", anchor="b",
        label="w", split="right", ratio=50, pi=str(bin_dir / "pi"),
        node=str(bin_dir / "node"), rex=str(bin_dir / "rex"), orb=str(bin_dir / "orb"),
        sandbox=None, reason=None,
    )
    base.update(extra)
    return types.SimpleNamespace(**base)


class RexPiOptOutTests(Base):
    def run_main(self, argv):
        runner = lambda command, **kw: types.SimpleNamespace(returncode=0, stdout="", stderr="")
        real = rex_pi.launch
        with mock.patch.object(sys, "argv", ["rex_pi.py", *argv]), mock.patch.object(
            rex_pi, "launch", lambda a: real(a, runner)
        ):
            return self.quiet(rex_pi.main)

    def base_argv(self, ws):
        return ["--workspace", str(ws), "--model", "m", "--thinking", "low",
                "--session", "s", "--anchor", "b", "--pi", str(self.bin / "pi"),
                "--node", str(self.bin / "node"), "--rex", str(self.bin / "rex")]

    def test_flag_with_reason(self):
        ws = self.tmp_path / "ws"
        ws.mkdir()
        code, out, err = self.run_main(self.base_argv(ws) + ["--no-sandbox", "--reason", "test it"])
        self.assertEqual(code, 0)
        self.assertIn("sandbox OFF", err)
        (line,) = self.log_lines()
        self.assertEqual((line["script"], line["reason"]), ("rex_pi.py", "test it"))

    def test_flag_without_reason(self):
        ws = self.tmp_path / "ws"
        ws.mkdir()
        code, out, err = self.run_main(self.base_argv(ws) + ["--no-sandbox"])
        self.assertEqual(code, 2)
        self.assertEqual(self.log_lines(), [])

    def test_env_with_and_without_reason(self):
        ws = self.tmp_path / "ws"
        ws.mkdir()
        os.environ["REX_TEAM_SANDBOX"] = "off"
        code, _, err = self.run_main(self.base_argv(ws))
        self.assertEqual(code, 2)
        self.assertIn("REX_TEAM_SANDBOX_REASON", err)
        os.environ["REX_TEAM_SANDBOX_REASON"] = "env reason"
        code, _, err = self.run_main(self.base_argv(ws))
        self.assertEqual(code, 0)
        (line,) = self.log_lines()
        self.assertEqual(line["reason"], "env reason")

    def test_log_under_root_refused(self):
        ws = self.tmp_path / "ws"
        ws.mkdir()
        os.environ["REX_TEAM_STATE_DIR"] = str(self.root / "st")
        code, _, err = self.run_main(self.base_argv(ws) + ["--no-sandbox", "--reason", "r"])
        self.assertEqual(code, 2)
        self.assertIn("host root", err)


class ReadinessOptOutTests(Base):
    def args(self, **extra):
        base = dict(
            pane="block:9", model="radius/m", thinking="low", provider="radius",
            session="s", smoke=False, workspace=None, timeout=1, pi=str(self.bin / "pi"),
            rex=str(self.bin / "rex"), orb=str(self.bin / "orb"), sandbox=False,
            reason="r1",
        )
        base.update(extra)
        return types.SimpleNamespace(**base)

    @staticmethod
    def runner(command, **kwargs):
        if "auth" in command:
            return types.SimpleNamespace(stdout='{"status": "ready", "provider": "radius"}')
        if "capture" in command:
            return types.SimpleNamespace(stdout="(radius) m • low\n")
        return types.SimpleNamespace(stdout="")

    def test_opt_out_recorded(self):
        result, out, err = self.quiet(rex_readiness.reset_readiness, self.args(), self.runner)
        self.assertEqual(result["state"], "reset verified")
        self.assertIn("sandbox OFF", err)
        (line,) = self.log_lines()
        self.assertEqual((line["script"], line["reason"]), ("rex_readiness.py", "r1"))

    def test_main_rules(self):
        argv = ["rex_readiness.py", "--pane", "b", "--model", "m", "--thinking", "low",
                "--session", "s", "--rex", str(self.bin / "rex")]
        with mock.patch.object(sys, "argv", argv + ["--no-sandbox"]):
            code, _, _ = self.quiet(rex_readiness.main)
        self.assertEqual(code, 2)
        os.environ["REX_TEAM_SANDBOX"] = "off"
        with mock.patch.object(sys, "argv", argv):
            code, _, err = self.quiet(rex_readiness.main)
        self.assertEqual(code, 2)
        self.assertIn("REX_TEAM_SANDBOX_REASON", err)

    def test_pi_with_sandbox_is_error(self):
        with self.assertRaises(rex_readiness.ReadinessError):
            rex_readiness.reset_readiness(self.args(sandbox=True), self.runner)

    def test_log_under_root_refused(self):
        os.environ["REX_TEAM_STATE_DIR"] = str(self.root / "st")
        with self.assertRaises(ValueError):
            self.quiet(rex_readiness.reset_readiness, self.args(), self.runner)

    def zoom_events(self, inspect_stdout, fail_restore=False):
        events = []

        def runner(command, **kwargs):
            events.append(command)
            if "auth" in command:
                return types.SimpleNamespace(stdout='{"status": "ready", "provider": "radius"}')
            if "inspect" in command:
                return types.SimpleNamespace(stdout=inspect_stdout)
            if "zoom" in command and fail_restore and command[-1] != "--on":
                raise subprocess.CalledProcessError(1, command)
            if "capture" in command:
                return types.SimpleNamespace(stdout="(radius) m • low\n")
            return types.SimpleNamespace(stdout="")

        result, _, err = self.quiet(rex_readiness.reset_readiness, self.args(), runner)
        zooms = [c[-1] for c in events if c[1] == "zoom"]
        return result, zooms, err

    def test_zoom_restored_to_prior_on(self):
        result, zooms, _ = self.zoom_events('{"block": {"zoomed": true}}')
        self.assertEqual(zooms, ["--on", "--on"])

    def test_zoom_restored_to_prior_off(self):
        result, zooms, _ = self.zoom_events('{"zoomed": false}')
        self.assertEqual(zooms, ["--on", "--off"])

    def test_zoom_unknown_defaults_off(self):
        result, zooms, _ = self.zoom_events("not json")
        self.assertEqual(zooms, ["--on", "--off"])

    def test_zoom_restore_failure_warns(self):
        result, zooms, err = self.zoom_events('{"zoomed": false}', fail_restore=True)
        self.assertIn("could not restore zoom", err)
        self.assertEqual(result["state"], "reset verified")
        self.assertTrue(result["warnings"])


class WorkerResultOptOutTests(Base):
    def run_main(self, argv):
        with mock.patch.object(sys, "argv", ["worker_result.py", *argv]):
            return self.quiet(worker_result.main)

    def setUp(self):
        super().setUp()
        self.ws = self.tmp_path / "ws"
        self.ws.mkdir()
        self.runs = self.tmp_path / "runs"
        self.runs.mkdir()

    def prep(self, *extra):
        return self.run_main(["prepare", "--slice", "s", "--workspace", str(self.ws),
                              "--runs-dir", str(self.runs), *extra])

    def test_flag_with_reason_in_dispatch(self):
        code, out, err = self.prep("--no-sandbox", "--reason", "host test")
        self.assertEqual(code, 0)
        self.assertIn("sandbox OFF", err)
        info = json.loads(out)
        dispatch = json.loads(Path(info["dispatch_path"]).read_text())
        self.assertEqual((dispatch["sandbox"], dispatch["sandbox_reason"]), (False, "host test"))
        (line,) = self.log_lines()
        self.assertEqual((line["script"], line["reason"]), ("worker_result.py prepare", "host test"))

    def test_flag_without_reason(self):
        code, _, _ = self.prep("--no-sandbox")
        self.assertEqual(code, 2)
        self.assertEqual(self.log_lines(), [])

    def test_env_with_and_without_reason(self):
        os.environ["REX_TEAM_SANDBOX"] = "off"
        code, _, err = self.prep()
        self.assertEqual(code, 2)
        os.environ["REX_TEAM_SANDBOX_REASON"] = "envwhy"
        code, out, _ = self.prep()
        self.assertEqual(code, 0)
        self.assertEqual(self.log_lines()[0]["reason"], "envwhy")

    def test_log_under_root_refused(self):
        os.environ["REX_TEAM_STATE_DIR"] = str(self.root / "st")
        code, _, err = self.prep("--no-sandbox", "--reason", "r")
        self.assertEqual(code, 2)
        self.assertEqual(list(self.runs.iterdir()), [])

    def test_sandbox_dispatch_records_mode(self):
        ws = self.root / "w"
        ws.mkdir()
        info = worker_result.prepare("s", ws, sandbox=True)
        dispatch = json.loads(Path(info["dispatch_path"]).read_text())
        self.assertEqual((dispatch["sandbox"], dispatch["sandbox_reason"]), (True, None))

    def test_copied_script_without_sandbox_py_is_clean(self):
        script = self.tmp_path / "alone" / "worker_result.py"
        script.parent.mkdir()
        shutil.copyfile(SCRIPTS / "worker_result.py", script)
        done = subprocess.run(
            [sys.executable, str(script), "prepare", "--slice", "s", "--workspace", str(self.ws)],
            capture_output=True, text=True, cwd=self.tmp_path,
        )
        self.assertEqual(done.returncode, 2)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn("sandbox.py", done.stderr)
        # publish still works standalone
        result = self.tmp_path / "alone" / "result.md"
        done = subprocess.run(
            [sys.executable, str(script), "publish", "--result", str(result),
             "--status", "blocked", "--changes", "c", "--checks", "k"],
            capture_output=True, text=True,
        )
        self.assertEqual(done.returncode, 0, done.stderr)


class VmWorkspaceTests(Base):
    def setUp(self):
        super().setUp()
        self.lead = self.tmp_path / "lead"
        (self.lead / "pkg").mkdir(parents=True)
        (self.lead / ".jj").mkdir()
        (self.lead / ".jj" / "x").write_text("secret")
        (self.lead / "__pycache__").mkdir()
        (self.lead / "__pycache__" / "a.pyc").write_bytes(b"\0")
        (self.lead / "a.txt").write_text("one\ntwo\n")
        (self.lead / "pkg" / "b.py").write_text("print(1)\n")
        (self.lead / "gone.txt").write_text("bye\n")
        self.out = self.tmp_path / "out" / "x.patch"
        # jj is not available everywhere: list every non-excluded lead entry as tracked
        def fake_tracked(src):
            found = []
            for base, dirs, names in os.walk(src):
                dirs[:] = [d for d in dirs if d not in vm_workspace.EXCLUDED]
                found += [os.path.relpath(os.path.join(base, n), src) for n in names + dirs
                          if os.path.islink(os.path.join(base, n)) or n in names]
            return found
        patcher = mock.patch.object(vm_workspace, "list_tracked", fake_tracked)
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *argv):
        code, out, err = self.quiet(vm_workspace.main, list(argv))
        return code, out, err

    def export(self):
        code, out, err = self.cli("export", "--src", str(self.lead), "--name", "w1")
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_export(self):
        info = self.export()
        self.assertEqual(info["host"], str(self.root / "w1"))
        self.assertEqual(info["vm"], "/work/w1")
        copy = self.root / "w1"
        self.assertTrue((copy / "pkg" / "b.py").is_file())
        self.assertFalse((copy / ".jj").exists())
        self.assertFalse((copy / "__pycache__").exists())
        code, _, err = self.cli("export", "--src", str(self.lead), "--name", "w1")
        self.assertEqual(code, 2)  # exists

    def test_export_skips_symlink_and_refuses_bad_name(self):
        (self.lead / "ln").symlink_to("a.txt")
        code, out, err = self.cli("export", "--src", str(self.lead), "--name", "w2")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.lexists(self.root / "w2" / "ln"))
        (self.lead / "ln").unlink()
        for bad in ("../x", "a/b", ".runs", ".."):
            code, _, _ = self.cli("export", "--src", str(self.lead), "--name", bad)
            self.assertEqual(code, 2)

    def test_collect_diff_and_patch_applies(self):
        self.export()
        copy = self.root / "w1"
        (copy / "a.txt").write_text("one\nTWO\nthree")
        (copy / "new.txt").write_text("hello\n")
        (copy / "gone.txt").unlink()
        (copy / "bin.dat").write_bytes(b"\x00\x01")
        code, out, err = self.cli("collect", "--src", str(self.lead), "--name", "w1",
                                  "--out", str(self.out))
        self.assertEqual(code, 0, err)
        info = json.loads(out)
        self.assertEqual((info["changed"], info["added"], info["removed"]),
                         (["a.txt"], ["new.txt"], ["gone.txt"]))
        self.assertEqual(info["rejected"], [])
        self.assertEqual(info["skipped"], [{"path": "bin.dat", "reason": "vm binary"}])
        patch = self.out.read_text()
        self.assertIn("--- a/a.txt\n+++ b/a.txt", patch)
        self.assertNotIn("bin.dat", patch)
        if shutil.which("patch"):
            work = self.tmp_path / "applied"
            shutil.copytree(self.lead, work)
            done = subprocess.run(["patch", "-p1", "-d", str(work), "-i", str(self.out)],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual((work / "a.txt").read_text(), "one\nTWO\nthree")
            self.assertEqual((work / "new.txt").read_text(), "hello\n")
            self.assertFalse((work / "gone.txt").exists())

    def test_collect_rejects_symlinks_and_outside_file(self):
        self.export()
        copy = self.root / "w1"
        secret = self.tmp_path / "outside.txt"
        secret.write_text("TOP-SECRET\n")
        (copy / "evil").symlink_to(secret)                 # new symlink to outside file
        (copy / "a.txt").unlink()
        (copy / "a.txt").symlink_to(secret)                # symlink replacing a tracked file
        (copy / "linkdir").symlink_to(self.tmp_path)       # symlinked directory
        (copy / "pkg" / "inner").symlink_to("../a.txt")
        fifo = copy / "fifo"
        os.mkfifo(fifo)
        code, out, err = self.cli("collect", "--src", str(self.lead), "--name", "w1",
                                  "--out", str(self.out))
        self.assertEqual(code, 0, err)
        info = json.loads(out)
        kinds = {item["path"]: item["kind"] for item in info["rejected"]}
        self.assertEqual(kinds, {"evil": "symlink", "a.txt": "symlink", "linkdir": "symlink",
                                 "pkg/inner": "symlink", "fifo": "special"})
        patch = self.out.read_text()
        self.assertNotIn("TOP-SECRET", patch)
        self.assertNotIn("evil", patch)
        self.assertNotIn("a.txt", patch)  # rejected, not turned into a deletion
        self.assertNotIn("linkdir", patch)

    def test_collect_patch_path_under_root_refused(self):
        self.export()
        for bad in (self.root / "p.patch", self.root / "w1" / "p.patch"):
            code, _, err = self.cli("collect", "--src", str(self.lead), "--name", "w1",
                                    "--out", str(bad))
            self.assertEqual(code, 2)
            self.assertFalse(bad.exists())
        link = self.tmp_path / "linkroot"
        link.symlink_to(self.root)
        code, _, _ = self.cli("collect", "--src", str(self.lead), "--name", "w1",
                              "--out", str(link / "p.patch"))
        self.assertEqual(code, 2)

    def test_collect_missing_or_symlinked_copy(self):
        code, _, _ = self.cli("collect", "--src", str(self.lead), "--name", "nope",
                              "--out", str(self.out))
        self.assertEqual(code, 2)
        (self.root / "ln").symlink_to(self.tmp_path)
        code, _, _ = self.cli("collect", "--src", str(self.lead), "--name", "ln",
                              "--out", str(self.out))
        self.assertEqual(code, 2)


class SendAndSubmitTests(Base):
    PROMPT = "You are a subagent. Do the synthetic readiness check and then stop now please."

    def make(self, captures):
        events = []
        shots = iter(captures)

        def runner(command, **kwargs):
            events.append(command[1])
            if command[1] == "capture":
                return types.SimpleNamespace(stdout=next(shots))
            return types.SimpleNamespace(stdout="")

        return events, runner

    def test_confirmed_first_capture(self):
        events, runner = self.make(["history\nworking...\n> \n"])
        sleeps = []
        self.assertTrue(rexio.send_and_submit(runner, "rex", "s", "p", self.PROMPT, sleeps.append))
        self.assertEqual(events, ["send", "send-key", "capture"])

    def test_retries_enter_when_prompt_stays(self):
        stuck = "header\n> " + self.PROMPT + "\n"
        events, runner = self.make([stuck, stuck, "working\n> \n"])
        self.assertTrue(rexio.send_and_submit(runner, "rex", "s", "p", self.PROMPT, lambda s: None))
        self.assertEqual(events, ["send", "send-key", "capture", "send-key", "capture",
                                  "send-key", "capture"])

    def test_wrapped_prompt_detected_and_gives_up(self):
        wrapped = "\n".join(
            [self.PROMPT[i:i + 20] for i in range(0, len(self.PROMPT), 20)]
        ) + "\n"
        events, runner = self.make([wrapped] * 3)
        self.assertFalse(rexio.send_and_submit(runner, "rex", "s", "p", self.PROMPT, lambda s: None))
        self.assertEqual(events.count("capture"), 3)
        self.assertEqual(events.count("send-key"), 3)  # initial + two retries

    def test_prompt_in_old_history_is_not_stuck(self):
        history = self.PROMPT + "\n" + "\n".join(f"line {i}" for i in range(20)) + "\n"
        events, runner = self.make([history])
        self.assertTrue(rexio.send_and_submit(runner, "rex", "s", "p", self.PROMPT, lambda s: None))

    def test_smoke_uses_it(self):
        ws = self.tmp_path / "w"
        ws.mkdir()
        with mock.patch.object(rex_readiness.rexio, "send_and_submit", return_value=True) as sub, \
                mock.patch.object(rex_readiness.worker_result, "wait",
                                  return_value={"state": "ready for review"}), \
                mock.patch.object(rex_readiness.sandbox, "opt_out", return_value="r"):
            result, _, _ = self.quiet(rex_readiness.smoke, None, "rex", "s", "p", ws, 1, False, "r")
        self.assertEqual(result, "ready")
        self.assertEqual(sub.call_count, 1)


if __name__ == "__main__":
    unittest.main()
