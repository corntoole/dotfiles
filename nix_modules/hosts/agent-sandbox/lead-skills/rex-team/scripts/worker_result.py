#!/usr/bin/env python3
"""Prepare, publish, and wait for one worker slice result."""

import argparse
import json
import os
from pathlib import Path
import re
import secrets
import stat
import tempfile
import time

STATUSES = ("ready for review", "blocked")
RESULT_RE = re.compile(
    r"# Worker result\n\n## Status\n([^\n]+)\n\n"
    r"## Changes\n(.*?)\n\n## Checks or blockers\n(.*?)\n?",
    re.DOTALL,
)


def _load_sandbox():
    try:
        import sandbox as sandbox_paths
    except ImportError:
        raise ValueError(
            "prepare needs sandbox.py beside worker_result.py; run the skill's copy of "
            "scripts/worker_result.py (the copy inside a run directory only publishes/waits)"
        ) from None
    return sandbox_paths


def _outside_workspace(path, workspace):
    if path == workspace or workspace in path.parents:
        raise ValueError("the result run directory must be outside the workspace")


def prepare(slice_name, workspace, parent=None, sandbox=False, reason=None):
    """Create a private run directory and return its dispatch information."""
    slice_name = slice_name.strip()
    if not slice_name:
        raise ValueError("slice must not be empty")
    workspace = Path(workspace).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise ValueError("workspace must be a directory")
    sandbox_paths = _load_sandbox()  # lazy: the copied script must stand alone
    if not sandbox:
        reason = sandbox_paths.opt_out(
            "worker_result.py prepare", reason,
            {"slice": slice_name, "workspace": str(workspace)},
        )
    parent_fd = None
    # The finally closes parent_fd also when a check below raises (review C7 m7).
    try:
        if sandbox:
            parent = parent or os.environ.get("REX_TEAM_RUNS_DIR")
            if not parent:
                # Keep the fd that _runs_dir_fd opened (O_NOFOLLOW): the path is
                # not resolved again, so a later swap of .runs is not followed
                # (review C6 m1).
                parent_fd = sandbox_paths._runs_dir_fd()[0]
                parent = sandbox_paths.host_root() / ".runs"
            sandbox_paths.to_vm_path(parent)  # ValueError when outside the host root
            sandbox_paths.to_vm_path(workspace)
        else:
            parent = parent or os.environ.get("REX_TEAM_RUNS_DIR") or tempfile.gettempdir()
        if parent_fd is None:
            parent = Path(parent).expanduser().resolve(strict=True)
            if not parent.is_dir():
                raise ValueError("result parent must be a directory")
        _outside_workspace(Path(parent), workspace)

        # The parent may be agent-writable (/work/.runs): only fd calls below it,
        # O_EXCL | O_NOFOLLOW, fchmod (review C5 M4).
        if parent_fd is None:
            parent_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        name = f"worker-result-{secrets.token_hex(6)}"
        os.mkdir(name, 0o700, dir_fd=parent_fd)
        run_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    finally:
        if parent_fd is not None:
            os.close(parent_fd)
    try:
        os.fchmod(run_fd, 0o700)
    except BaseException:
        os.close(run_fd)
        raise
    run_dir = parent / name
    result_path = run_dir / "result.md"
    dispatch_path = run_dir / "dispatch.json"
    dispatch = {
        "slice": slice_name,
        "workspace": str(workspace),
        "runs_dir": str(parent),
        "result_path": str(result_path),
        "sandbox": bool(sandbox),
        "sandbox_reason": None if sandbox else reason,
    }
    try:
        if sandbox:
            script = run_dir / "worker_result.py"
            _write_new(run_fd, "worker_result.py", Path(__file__).resolve().read_bytes(), 0o700)
            dispatch["result_path_vm"] = sandbox_paths.to_vm_path(result_path)
            dispatch["publish_script_vm"] = sandbox_paths.to_vm_path(script)
            dispatch["workspace_vm"] = sandbox_paths.to_vm_path(workspace)
        _write_new(run_fd, "dispatch.json", (json.dumps(dispatch, indent=2) + "\n").encode(), 0o600)
    finally:
        os.close(run_fd)
    return {**dispatch, "dispatch_path": str(dispatch_path)}


def _write_new(dir_fd, name, data, mode):
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=dir_fd)
    try:
        os.fchmod(fd, mode)
        view = memoryview(data)
        while view:
            view = view[os.write(fd, view):]
    finally:
        os.close(fd)


JUDGE_NAME_RE = re.compile(r"^judge-[a-z0-9][a-z0-9-]{0,47}-[0-9a-f]{12}$")
JUDGE_RESULT_RE = re.compile(
    r"^/var/lib/rex-judge/judge-[a-z0-9][a-z0-9-]{0,47}-[0-9a-f]{12}/result\.md$")
JUDGE_UID = 1002  # lead.nix judgeUid
LEAD_UID = 1001  # lead.nix leadUid


def _is_lead():
    # The VM lead never publishes. Managed settings allow the judge publish
    # command with no prompt for every Claude in the VM (C11 S1: with
    # allowManagedPermissionRulesOnly the judge's own allow rule is ignored);
    # as lead it would write a file of the lead's choice with no prompt.
    return os.getuid() == LEAD_UID


def _is_judge():
    # By uid, with no name lookup: a lookup error cannot make it fail open
    # (review C7 m8).
    return os.getuid() == JUDGE_UID


def prepare_judge(slice_name, workspace):
    """vm-lead judge run (review C4 M2): the judge reads WORKSPACE (under the
    review dir, which agent cannot read) and writes RESULT_DIR/judge-.../
    result.md (the judge creates that dir; agent cannot write there). The
    lead cannot create it, so only the path is chosen here; the dispatch
    record goes to the lead's state dir."""
    sandbox_paths = _load_sandbox()
    if not sandbox_paths.vm_lead():
        raise ValueError("--judge needs REX_TEAM_MODE=vm-lead")
    slug = re.sub(r"[^a-z0-9-]+", "-", slice_name.strip().lower()).strip("-")[:48] or "slice"
    workspace = Path(workspace).expanduser().resolve(strict=True)
    review = sandbox_paths.review_dir().resolve(strict=True)
    if review not in workspace.parents:
        raise ValueError(f"judge workspace must be below {review}")
    results = sandbox_paths.result_dir().resolve(strict=True)
    run_dir = results / f"judge-{slug}-{secrets.token_hex(6)}"
    if os.path.lexists(run_dir):
        raise ValueError(f"{run_dir} exists")
    dispatch = {
        "slice": slice_name.strip(), "workspace": str(workspace), "judge": True,
        "run_dir": str(run_dir), "result_path": str(run_dir / "result.md"),
        "sandbox": True, "sandbox_reason": None,
    }
    state = sandbox_paths.state_dir() / "dispatch"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = state / f"{run_dir.name}.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(dispatch, stream, indent=2)
        stream.write("\n")
    return {**dispatch, "dispatch_path": str(path)}


RESULT_ENV = "WORKER_RESULT_PATH"


def publish(result_path, status, changes, checks):
    """Write a complete result beside its target, then rename it into place.

    When WORKER_RESULT_PATH is set (judge panes), it is the only path allowed:
    a --result for any other path is refused (review C5 M1). The write goes
    through an O_NOFOLLOW fd of the result's directory, never by path."""
    if _is_lead():
        raise ValueError("the VM lead does not publish worker results (uid 1001)")
    pinned = os.environ.get(RESULT_ENV, "").strip()
    judge = _is_judge()
    if pinned:
        if result_path and Path(result_path) != Path(pinned):
            raise ValueError(f"--result must be {pinned} (set by the pane)")
        result_path = pinned
    if not result_path:
        raise ValueError("give --result")
    result_path = Path(result_path).expanduser()
    if not result_path.is_absolute():
        raise ValueError("result path must be absolute")
    if pinned and result_path.name != "result.md":
        raise ValueError("pinned result path must end in result.md")
    if judge and not JUDGE_RESULT_RE.match(str(result_path)):
        # Also with no WORKER_RESULT_PATH (review C6 m2).
        raise ValueError("as judge, publish writes only RESULT_DIR/judge-NAME/result.md")
    if status not in STATUSES:
        raise ValueError(f"status must be one of: {', '.join(STATUSES)}")
    if not changes.strip() or not checks.strip():
        raise ValueError("changes and checks or blockers must not be empty")
    body = (
        f"# Worker result\n\n## Status\n{status}\n\n"
        f"## Changes\n{changes.strip()}\n\n"
        f"## Checks or blockers\n{checks.strip()}\n"
    )
    dir_fd = os.open(result_path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    temporary = f".result-{secrets.token_hex(6)}"
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                             0o640, dir_fd=dir_fd)
        try:
            os.fchmod(descriptor, 0o640)  # judge results: the lead reads them through its group
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                stream.write(body)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, result_path.name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        except BaseException:
            try:
                os.unlink(temporary, dir_fd=dir_fd)
            except FileNotFoundError:
                pass
            raise
    finally:
        os.close(dir_fd)


def read_result(result_path):
    """Return a complete result, or None while it is absent or incomplete."""
    try:
        fd = os.open(str(result_path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > (1 << 20):
            return None
        with os.fdopen(os.dup(fd), "rb") as stream:
            body = stream.read(1 << 20).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)
    match = RESULT_RE.fullmatch(body)
    if not match:
        return None
    status, changes, checks = match.groups()
    if status not in STATUSES or not changes.strip() or not checks.strip():
        return None
    return {"state": status, "result_path": str(result_path)}


def wait(result_path, timeout, poll_interval=0.1):
    """Wait for one exact result path without treating expiry as a verdict."""
    result_path = Path(result_path).expanduser()
    if not result_path.is_absolute():
        raise ValueError("result path must be absolute")
    if timeout < 0 or poll_interval <= 0:
        raise ValueError("timeout must be nonnegative and poll interval positive")
    deadline = time.monotonic() + timeout
    while True:
        result = read_result(result_path)
        if result is not None:
            return result
        if time.monotonic() >= deadline:
            return {"state": "no result yet", "result_path": str(result_path)}
        time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("prepare", help="create a private result path")
    command.add_argument("--slice", required=True)
    command.add_argument("--workspace", required=True)
    command.add_argument("--parent", help="existing parent for the private run directory")
    command.add_argument(
        "--runs-dir",
        help="parent directory for the run directory "
        "(default: REX_TEAM_RUNS_DIR, else the system temp directory)",
    )

    command.add_argument("--sandbox", dest="sandbox", action="store_true", default=None,
                         help="worker runs in the OrbStack VM (default; see REX_TEAM_SANDBOX)")
    command.add_argument("--no-sandbox", dest="sandbox", action="store_false",
                         help="worker runs on the host (needs --reason)")
    command.add_argument("--reason", help="why the sandbox is off (required with --no-sandbox)")
    command.add_argument("--judge", action="store_true",
                         help="vm-lead: judge run (workspace under the review dir, result in the judge dir)")

    command = commands.add_parser("publish", help="atomically publish a Markdown result")
    command.add_argument("--result", help="result path (judge panes: from WORKER_RESULT_PATH)")
    command.add_argument("--status", required=True, choices=STATUSES)
    command.add_argument("--changes", required=True)
    command.add_argument("--checks", required=True)

    command = commands.add_parser("wait", help="wait for one exact result path")
    command.add_argument("--result", required=True)
    command.add_argument("--timeout", required=True, type=float)
    command.add_argument("--poll-interval", type=float, default=0.1)
    args = parser.parse_args()

    try:
        if args.command == "prepare" and args.judge:
            output = prepare_judge(args.slice, args.workspace)
        elif args.command == "prepare":
            sandbox_paths = _load_sandbox()
            enabled, reason = sandbox_paths.resolve_mode(args.sandbox, args.reason)
            output = prepare(
                args.slice, args.workspace, args.runs_dir or args.parent, enabled, reason,
            )
        elif args.command == "publish":
            output = publish(args.result, args.status, args.changes, args.checks)
        else:
            output = wait(args.result, args.timeout, args.poll_interval)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(output))
    return 1 if output and output.get("state") == "no result yet" else 0


if __name__ == "__main__":
    raise SystemExit(main())
