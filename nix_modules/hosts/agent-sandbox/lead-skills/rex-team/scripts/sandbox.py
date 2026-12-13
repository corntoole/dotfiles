"""Shared helpers for running workers inside the OrbStack agent sandbox."""

import hashlib
import json
import os
import secrets
import shlex
import stat
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

SANDBOX_MACHINE = "agent-sandbox"
SANDBOX_USER = "agent"
VM_ROOT = "/work"
DEFAULT_HOST_ROOT = "~/agent-work/vm"
OFF_VALUES = ("off", "0", "false")
MODE_ENV = "REX_TEAM_MODE"
# `rex ... --shell=none` resolves the program in the Rex service PATH, which
# has no bash on NixOS; use the system profile path. `-l` loads /etc/profile,
# which sets agent's PATH and proxy.
VM_BASH = "/run/current-system/sw/bin/bash"
TEAM_SESSION = "rex-team"
JUDGE_SERVER_ENV = "REX_JUDGE_SERVER"
REVIEW_DIR_ENV = "REX_TEAM_REVIEW_DIR"
RESULT_DIR_ENV = "REX_TEAM_RESULT_DIR"
DEFAULT_REVIEW_DIR = "/var/lib/rex-review"
DEFAULT_RESULT_DIR = "/var/lib/rex-judge"
LOG_LIMIT = 1 << 20


class SandboxConfigError(ValueError):
    """Invalid sandbox configuration or opt-out request."""


def vm_lead():
    """True when the lead itself runs in the VM (REX_TEAM_MODE=vm-lead).

    Then `rex` talks to the VM login server, every pane runs as `agent` in the
    VM, and workers start without `orb`. Paths are already VM paths (/work).
    """
    return os.environ.get(MODE_ENV, "").strip() == "vm-lead"


def host_root():
    """Return the host root, honoring REX_TEAM_AGENT_WORK at call time."""
    default = VM_ROOT if vm_lead() else DEFAULT_HOST_ROOT
    return Path(os.environ.get("REX_TEAM_AGENT_WORK") or default).expanduser().resolve()


def to_vm_path(host_path):
    """Map a host path under the host root to its path inside the VM."""
    resolved = Path(host_path).expanduser().resolve()
    root = host_root()
    try:
        relative = resolved.relative_to(root)
    except ValueError:
        raise ValueError(f"path is not under {root}: {resolved}") from None
    if vm_lead():
        return str(resolved)  # lead and agent share one filesystem: same path
    return str(Path(VM_ROOT) / relative)


def orb_argv(orb, workdir_vm, command_str):
    return [
        str(orb), "run", "-m", SANDBOX_MACHINE, "-u", SANDBOX_USER,
        "-w", workdir_vm, "bash", "-lc", command_str,
    ]


def worker_argv(orb, workdir_vm, command_str):
    """Pane argv for a sandboxed worker: plain login bash in vm-lead mode (the
    pane already runs as agent in the VM), else `orb run` from the Mac."""
    if vm_lead():
        return [VM_BASH, "-lc", command_str]
    return orb_argv(orb, workdir_vm, command_str)


class RexError(RuntimeError):
    """A rex command failed in vm-lead mode."""


def require_vm_rex():
    """vm-lead mode: never let `rex` start a personal server as the lead uid
    (its panes would run as lead, review C4 m5). Set REX_AUTOSTART=false for
    this process and its children, and require REX_SERVER."""
    if not vm_lead():
        return
    os.environ["REX_AUTOSTART"] = "false"
    if not os.environ.get("REX_SERVER", "").strip():
        raise RexError("REX_SERVER is not set (log in as lead with a login shell)")


def judge_server():
    server = os.environ.get(JUDGE_SERVER_ENV, "").strip()
    if not server:
        raise RexError(f"{JUDGE_SERVER_ENV} is not set")
    return server


def review_dir():
    return Path(os.environ.get(REVIEW_DIR_ENV) or DEFAULT_REVIEW_DIR)


def result_dir():
    return Path(os.environ.get(RESULT_DIR_ENV) or DEFAULT_RESULT_DIR)


def rex_base(rex, server=None):
    return [str(rex), "-S", server] if server else [str(rex)]


def _rex_json(runner, argv, timeout=30):
    try:
        completed = runner(argv, capture_output=True, text=True, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RexError(f"{argv[1]} failed: {error}") from error
    if completed.returncode:
        raise RexError(f"{' '.join(argv[1:3])} exited {completed.returncode}: "
                       f"{(completed.stderr or completed.stdout).strip()[:300]}")
    return first_json(completed.stdout)


def first_json(text):
    """Parse the first JSON value in TEXT (`rex run --json --wait` prints
    indented JSON, then the command may print more)."""
    return json.JSONDecoder().raw_decode(text.lstrip())[0]


def _session_state_file(server):
    key = server or os.environ.get("REX_SERVER", "") or "default"
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    return state_dir() / f"team-session-{digest}.json"


def team_session(rex, runner=subprocess.run, label=TEAM_SESSION, server=None, cwd=VM_ROOT):
    """Return (session_id, anchor_block) of the team session on SERVER.

    The id is kept in the lead's own state dir. A session is never adopted by
    its label: workers drive the same Rex account and could plant a decoy
    session (review C4 m4). A recorded session is reused while it exists and
    still has a placed block; else a new one is created and recorded."""
    base = rex_base(rex, server)
    path = _session_state_file(server)
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        saved = {}
    sid = saved.get("session_id")
    if sid:
        sessions = _rex_json(runner, [*base, "ls", "--json"]).get("sessions", [])
        if any(item.get("session_id") == sid for item in sessions):
            blocks = _rex_json(runner, [*base, "block", "ls", "-s", sid, "--json"])
            placed = [b["block_id"] for b in blocks.get("blocks", []) if b.get("placement") == "placed"]
            if placed:
                return sid, placed[0]
    created = _rex_json(runner, [*base, "new", label, "--json", "--cwd", str(cwd)])
    sid, anchor = created["session_id"], created["initial_windows"][0]["block_ids"][0]
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps({"session_id": sid, "label": label, "server": server}) + "\n")
    os.replace(tmp, path)
    return sid, anchor


def _runs_dir_fd():
    """O_NOFOLLOW fd of HOST_ROOT/.runs on the host-root filesystem."""
    root = host_root()
    root_fd = os.open(str(root), os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.mkdir(".runs", 0o755, dir_fd=root_fd)
        except FileExistsError:
            pass
        runs_fd = os.open(".runs", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        if os.fstat(runs_fd).st_dev != os.fstat(root_fd).st_dev:
            os.close(runs_fd)
            raise RexError(f"{root}/.runs is not on the host-root filesystem")
        return runs_fd, os.fstat(root_fd).st_dev
    finally:
        os.close(root_fd)


def _read_log(runs_fd, name, dev):
    """Read an agent-written log without following links (review C4 M1): a
    regular file, one link, on the host-root filesystem, at most LOG_LIMIT."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=runs_fd)
    except OSError as error:
        return f"[vm_run: log not readable: {error.strerror}]"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_dev != dev:
            return "[vm_run: log refused: not a plain regular file]"
        with os.fdopen(os.dup(fd), "rb") as stream:
            return stream.read(LOG_LIMIT).decode("utf-8", errors="replace")
    finally:
        os.close(fd)


def vm_run(rex, command_str, cwd=VM_ROOT, session=None, timeout=600, runner=subprocess.run):
    """Run COMMAND_STR as agent in the VM (vm-lead mode); return (code, output).

    Uses `rex run --wait` in the team session (rex returns only the exit
    status). Output goes to a log under /work/.runs, which agent can change:
    it is untrusted text, read only through _read_log."""
    if not vm_lead():
        raise RexError("vm_run needs REX_TEAM_MODE=vm-lead")
    require_vm_rex()
    session = session or team_session(rex, runner)[0]
    runs_fd, dev = _runs_dir_fd()
    name = f"vm-run-{secrets.token_hex(8)}.log"
    os.close(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=runs_fd))
    log = str(host_root() / ".runs" / name)
    wrapped = f"( {command_str} ) > {shlex.quote(log)} 2>&1"
    argv = [str(rex), "run", "--wait", "--json", "--focus=false", "-s", session,
            "-c", str(cwd), "--label", "vm-run", "--shell=none", "--", VM_BASH, "-lc", wrapped]
    try:
        completed = runner(argv, capture_output=True, text=True, check=False, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RexError(f"rex run failed: {error}") from error
    try:
        block = first_json(completed.stdout)["block_ids"][0]
        runner([str(rex), "block", "close", "-s", session, block],
               capture_output=True, text=True, check=False, timeout=30)
    except (ValueError, KeyError, IndexError, OSError, subprocess.SubprocessError):
        pass
    try:
        output = _read_log(runs_fd, name, dev)
        try:
            os.unlink(name, dir_fd=runs_fd)
        except OSError:
            pass
    finally:
        os.close(runs_fd)
    return completed.returncode, output


def sandbox_enabled(flag=None):
    """True/False are explicit; None consults REX_TEAM_SANDBOX (default on)."""
    if flag is not None:
        return bool(flag)
    value = os.environ.get("REX_TEAM_SANDBOX", "").strip().lower()
    return value not in OFF_VALUES


def resolve_mode(flag=None, reason=None):
    """Return (enabled, reason); disabling needs an explicit reason.

    --no-sandbox (flag False) needs a reason. With no flag, REX_TEAM_SANDBOX=off
    needs REX_TEAM_SANDBOX_REASON. Anything else is an error (SandboxConfigError).
    """
    if flag is True:
        return True, None
    if flag is False:
        reason = (reason or "").strip()
        if not reason:
            raise SandboxConfigError("--no-sandbox needs --reason TEXT")
        return False, reason
    if sandbox_enabled(None):
        return True, None
    reason = os.environ.get("REX_TEAM_SANDBOX_REASON", "").strip()
    if not reason:
        raise SandboxConfigError("REX_TEAM_SANDBOX=off needs REX_TEAM_SANDBOX_REASON")
    return False, reason


def state_dir():
    return Path(
        os.environ.get("REX_TEAM_STATE_DIR") or "~/.local/state/rex-team"
    ).expanduser()


def under_root(path, root):
    """True when path is root or inside it, comparing case-insensitively (APFS)."""
    path = Path(os.path.realpath(path))
    fold = lambda p: Path(unicodedata.normalize("NFC", str(p)).casefold())
    path, root = fold(path), fold(Path(os.path.realpath(root)))
    return path == root or root in path.parents


def record_opt_out(script, reason, details=None):
    """Append one JSON line to the opt-out log; refuse a log under the host root."""
    directory = state_dir().absolute()
    resolved = Path(os.path.realpath(directory))
    root = host_root()
    if under_root(resolved, root):
        raise SandboxConfigError(
            f"opt-out log directory must not be under the host root {root}: {resolved}"
        )
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    line = json.dumps({
        "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "script": script,
        "reason": reason,
        "cwd": os.getcwd(),
        "pid": os.getpid(),
        "details": details or {},
    }, sort_keys=True)
    log = Path(os.path.realpath(directory)) / "sandbox-optout.log"
    descriptor = os.open(log, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as stream:
        stream.write(line + "\n")
    _unified_log(line)
    return log


def _unified_log(line):
    """Best effort copy to the macOS unified log, which a sandboxed command cannot rewrite."""
    logger = "/usr/bin/logger"
    if not os.path.exists(logger):
        return
    try:
        subprocess.run([logger, "-t", "rex-team-optout", "--", line[:900]],
                       check=False, timeout=5, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        pass


def opt_out(script, reason, details=None, what=None):
    """Warn on stderr and record the opt-out."""
    reason = (reason or os.environ.get("REX_TEAM_SANDBOX_REASON") or "").strip()
    if not reason:
        raise SandboxConfigError("sandbox opt-out needs a reason")
    print(f"WARNING: sandbox OFF for {what or script} (opt-out): {reason}", file=sys.stderr)
    record_opt_out(script, reason, details)
    return reason
