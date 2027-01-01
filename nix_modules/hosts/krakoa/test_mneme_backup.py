import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest


SCRIPT = Path(__file__).resolve().parents[2] / "home" / "mneme-backup.py"
FAKE = """
import os, pathlib, stat, sys, time
home = pathlib.Path(os.environ['FAKE_HOME'])
state = home / 'state'
label = 'org.nix-community.home.optchatd'
domain = f'gui/{os.getuid()}'
mode = os.environ['MODE']
name = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
with (home / 'calls').open('a') as log:
    print(args[0] if name == 'launchctl' else name, file=log)
if name == 'sleep':
    assert args == ['1']
    sys.exit(0)
if name == 'python':
    assert args == ['-P', '-s', '-B', '-m', 'optchat.backup']
    assert os.environ['HOME'] == str(home)
    assert os.environ['PYTHONPATH'] == str(home / 'source')
    assert state.read_text() == 'absent'
    assert stat.S_IMODE((home / 'Backups' / 'optchat').stat().st_mode) == 0o700
    if mode == 'signal':
        (home / 'running').touch()
        time.sleep(20)
    sys.exit(7 if mode == 'backup-fail' else 0)
if args[0] == 'print':
    assert args == ['print', f'{domain}/{label}']
    current = state.read_text()
    if current == 'stopping' and mode != 'stop-timeout':
        state.write_text('absent')
    elif current == 'starting':
        state.write_text('loaded')
    sys.exit(113 if current in ('absent', 'starting') else 0)
if args[0] == 'bootout':
    assert args == ['bootout', f'{domain}/{label}']
    if mode == 'bootout-fail':
        sys.exit(5)
    state.write_text('stopping')
    if mode == 'in-progress':
        sys.exit(36)
else:
    assert args == ['bootstrap', domain, str(home / 'Library' / 'LaunchAgents' / f'{label}.plist')]
    if mode == 'restart-fail':
        sys.exit(5)
    if mode == 'retry' and not (home / 'retry').exists():
        (home / 'retry').touch()
        sys.exit(5)
    state.write_text('starting')
"""


class BackupTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.target = self.home / "Backups" / "optchat"
        for name in ("launchctl", "sleep", "python"):
            fake = self.home / name
            fake.write_text(f"#!{sys.executable}\n{FAKE}")
            fake.chmod(stat.S_IRWXU)

    def start(self, mode, state):
        (self.home / "state").write_text(state)
        return subprocess.Popen(
            [sys.executable, str(SCRIPT), str(self.home), str(self.target),
             *(str(self.home / name) for name in ("source", "python", "launchctl", "sleep"))],
            env=dict(os.environ, FAKE_HOME=str(self.home), MODE=mode),
            stderr=subprocess.PIPE,
        )

    def check_backup(self, mode, code, actions, initial="loaded", final="loaded"):
        with self.start(mode, initial) as process:
            _, err = process.communicate(timeout=10)
            self.assertEqual(process.returncode, code, err.decode())
        self.assert_state(actions, final)

    def assert_state(self, actions, final):
        calls = (self.home / "calls").read_text().splitlines()
        self.assertEqual([call for call in calls if call not in ("print", "sleep")], actions)
        self.assertEqual((self.home / "state").read_text(), final)
        return calls

    def test_waits_for_stop_and_retries_start(self):
        self.check_backup("retry", 0, ["bootout", "python", "bootstrap", "bootstrap"])
        calls = (self.home / "calls").read_text().splitlines()
        self.assertIn("sleep", calls[calls.index("bootout"):calls.index("python")])
        self.assertIn("sleep", calls[calls.index("bootstrap"):])

    def test_backup_failure_restores_job(self):
        self.check_backup("backup-fail", 7, ["bootout", "python", "bootstrap"])

    def test_initially_absent_job_stays_absent(self):
        self.check_backup("normal", 0, ["python"], "absent", "absent")

    def test_bootout_in_progress_still_backs_up_and_restarts(self):
        self.check_backup("in-progress", 0, ["bootout", "python", "bootstrap"])

    def test_bootout_failure_skips_backup(self):
        self.check_backup("bootout-fail", 1, ["bootout"])

    def test_stop_timeout_skips_backup_and_attempts_recovery(self):
        self.check_backup("stop-timeout", 1, ["bootout"], final="stopping")

    def test_restart_failure_is_bounded(self):
        self.check_backup("restart-fail", 1, ["bootout", "python"] + ["bootstrap"] * 20,
                          final="absent")

    def test_term_during_backup_restores_job(self):
        with self.start("signal", "loaded") as process:
            try:
                deadline = time.monotonic() + 5
                while not (self.home / "running").exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue((self.home / "running").exists())
                process.send_signal(signal.SIGTERM)
                _, err = process.communicate(timeout=8)
                self.assertEqual(process.returncode, 128 + signal.SIGTERM, err.decode())
            finally:
                if process.poll() is None:
                    process.terminate()
        self.assert_state(["bootout", "python", "bootstrap"], "loaded")
