import fcntl
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


LABEL = "org.nix-community.home.optchatd"
ATTEMPTS = 20
BACKUP_SECONDS = 600


def backup(home, target, source, python, launchctl, sleep):
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    plist = str(home / "Library" / "LaunchAgents" / f"{LABEL}.plist")
    interrupted = 0

    def note_signal(signum, _frame):
        # Defer signals through launchctl transitions and recovery.
        nonlocal interrupted
        interrupted = 128 + signum

    for signum in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, note_signal)

    def ctl(*args, **kwargs):
        return subprocess.run([launchctl, *args], start_new_session=True, **kwargs)

    def job():
        result = ctl("print", service, stdout=subprocess.PIPE, text=True,
                     stderr=subprocess.PIPE)
        if result.returncode == 113:  # launchctl: service not found
            return None
        if result.returncode:
            raise RuntimeError(f"Cannot check {service}: {result.stderr.strip()}")
        return True

    def retry(action, error):
        for attempt in range(ATTEMPTS):
            if action():
                return
            if attempt + 1 < ATTEMPTS:
                subprocess.run([sleep, "1"], check=True, start_new_session=True)
        raise RuntimeError(error)

    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    target.chmod(0o700)
    with (target / ".mneme-backup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = job()
        if interrupted:
            return interrupted
        try:
            if before is not None:
                # bootout can report an error (36, in progress) and still unload
                # the job, so look at the job and not at the exit code. The backup
                # takes the store lock and fails if a daemon still holds it.
                ctl("bootout", service)
                retry(lambda: job() is None, "optchatd did not stop")
            if interrupted:
                return interrupted
            env = {key: value for key, value in os.environ.items() if not key.startswith("PYTHON")}
            env.update(HOME=str(home), PYTHONPATH=source)
            with subprocess.Popen([python, "-P", "-s", "-B", "-m", "optchat.backup"],
                                  env=env, start_new_session=True) as child:
                deadline = time.monotonic() + BACKUP_SECONDS
                status = 1
                while not interrupted and time.monotonic() < deadline:
                    try:
                        status = child.wait(timeout=0.2)
                        break
                    except subprocess.TimeoutExpired:
                        pass
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
        finally:
            if before is not None:
                bootstrap_ok = False

                def restore():
                    nonlocal bootstrap_ok
                    if not bootstrap_ok:
                        bootstrap_ok = ctl("bootstrap", domain, plist).returncode == 0
                    return bootstrap_ok and job() is not None

                try:
                    # Wait for a bootout that is still in progress.
                    retry(lambda: job() is None, "optchatd did not stop")
                except RuntimeError:
                    pass  # it was never unloaded: it is still there
                else:
                    retry(restore, "Cannot start optchatd again")
        return interrupted or (status if status >= 0 else 128 - status)


if __name__ == "__main__":
    home, target, *args = sys.argv[1:]
    try:
        sys.exit(backup(Path(home), Path(target), *args))
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"mneme-backup: {exc}")
