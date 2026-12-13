#!/usr/bin/env python3
"""Preflight Pi and Node, then open one direct-executed Rex Pi pane."""

import argparse
import os
from pathlib import Path
import json
import shlex
import shutil
import subprocess
import sys

import sandbox


class LaunchError(RuntimeError):
    pass


def executable(value, name, search_path):
    """Return an absolute executable path without installing anything."""
    found = shutil.which(value or name, path=search_path)
    if not found:
        raise LaunchError(f"{name} is not available: {value or name}")
    try:
        path = Path(found).expanduser().resolve(strict=True)
    except OSError as error:
        raise LaunchError(f"cannot resolve {name}: {found}: {error}") from error
    if not path.is_file() or not os.access(path, os.X_OK):
        raise LaunchError(f"{name} is not executable: {path}")
    return path


def preflight(pi, node, child_path):
    """Check both tools with the PATH that the Pi child will receive."""
    environment = os.environ.copy()
    environment["PATH"] = child_path
    for name, command in (("Node", [str(node), "--version"]), ("Pi", [str(pi), "--version"])):
        try:
            completed = subprocess.run(
                command,
                env=environment,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise LaunchError(f"{name} preflight failed: {error}") from error
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip()
            raise LaunchError(f"{name} preflight exited {completed.returncode}: {detail}")
    return environment


def sandbox_preflight(orb, workdir_vm, runner=subprocess.run):
    command = sandbox.orb_argv(orb, workdir_vm, "pi --version && node --version")
    try:
        completed = runner(command, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LaunchError(f"sandbox preflight failed: {error}") from error
    if completed.returncode:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise LaunchError(f"sandbox preflight exited {completed.returncode}: {detail}")


def launch_sandbox(args, workspace, runner=subprocess.run):
    try:
        workspace_vm = sandbox.to_vm_path(workspace)
    except ValueError as error:
        raise LaunchError(f"sandbox mode needs a workspace under {sandbox.host_root()}: {error}") from error
    search_path = os.environ.get("PATH", "")
    rex = executable(args.rex, "rex", search_path)
    session = args.session or os.environ.get("REX_SESSION")
    anchor = args.anchor or os.environ.get("REX_BLOCK")
    if sandbox.vm_lead():
        # The lead is in the VM: panes already run as agent; no orb.
        orb = None
        try:
            sandbox.require_vm_rex()
            if not session or not anchor:
                session, anchor = sandbox.team_session(rex, runner)
            code, output = sandbox.vm_run(rex, "pi --version && node --version", workspace_vm,
                                          session, timeout=60, runner=runner)
        except sandbox.RexError as error:
            raise LaunchError(f"sandbox preflight failed: {error}") from error
        if code:
            raise LaunchError(f"sandbox preflight exited {code}: {output.strip()[:300]}")
    else:
        orb = executable(args.orb, "orb", search_path)
        if not session or not anchor:
            raise LaunchError("provide --session and --anchor, or set REX_SESSION and REX_BLOCK")
        sandbox_preflight(orb, workspace_vm, runner)
    pane = sandbox.worker_argv(
        orb, workspace_vm,
        f"exec pi --model {shlex.quote(args.model)} --thinking {shlex.quote(args.thinking)}",
    )
    command = [
        str(rex), "split", "-s", session, "-b", anchor,
        "--split", args.split, "--ratio", str(args.ratio),
        "--label", args.label, "--focus=false", "-c", str(workspace),
        "--json", "--shell=none", "--", *pane,
    ]
    try:
        completed = runner(command, check=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise LaunchError(f"Rex launch failed: {error}") from error
    print(json.dumps({
        "sandbox": True,
        "machine": sandbox.SANDBOX_MACHINE,
        "workspace_vm": workspace_vm,
        "vm_lead": sandbox.vm_lead(),
        "session": session,
    }))
    return completed.returncode


def launch(args, runner=subprocess.run):
    workspace = Path(args.workspace).expanduser().resolve(strict=True)
    if not workspace.is_dir():
        raise LaunchError("workspace must be a directory")
    if sandbox.sandbox_enabled(args.sandbox):  # main() already validated the reason
        return launch_sandbox(args, workspace, runner)
    if sandbox.vm_lead():
        raise LaunchError("--no-sandbox is not available in vm-lead mode (workers run as agent)")
    reason = sandbox.opt_out(
        "rex_pi.py", getattr(args, "reason", None),
        {"workspace": str(workspace), "label": args.label}, what="this pane",
    )
    search_path = os.environ.get("PATH", "")
    pi = executable(args.pi, "pi", search_path)
    node = executable(args.node, "node", search_path)
    rex = executable(args.rex, "rex", search_path)

    # Keep existing tool access, but put the checked executables' directories first.
    path_entries = [str(pi.parent), str(node.parent), *search_path.split(os.pathsep)]
    child_path = os.pathsep.join(dict.fromkeys(entry for entry in path_entries if entry))
    preflight(pi, node, child_path)

    session = args.session or os.environ.get("REX_SESSION")
    anchor = args.anchor or os.environ.get("REX_BLOCK")
    if not session or not anchor:
        raise LaunchError("provide --session and --anchor, or set REX_SESSION and REX_BLOCK")
    command = [
        str(rex),
        "split",
        "-s",
        session,
        "-b",
        anchor,
        "--split",
        args.split,
        "--ratio",
        str(args.ratio),
        "--label",
        args.label,
        "--focus=false",
        "-c",
        str(workspace),
        "--json",
        "--shell=none",
        "--",
        "/usr/bin/env",
        f"PATH={child_path}",
        str(pi),
        "--model",
        args.model,
        "--thinking",
        args.thinking,
    ]
    try:
        code = runner(command, check=True).returncode
    except (OSError, subprocess.CalledProcessError) as error:
        raise LaunchError(f"Rex launch failed: {error}") from error
    print(json.dumps({
        "sandbox": False, "machine": None, "workspace_vm": None, "reason": reason,
    }))
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--thinking", required=True)
    parser.add_argument("--session", help="Rex session; defaults to REX_SESSION")
    parser.add_argument("--anchor", help="Rex anchor block; defaults to REX_BLOCK")
    parser.add_argument("--label", default="pi-worker")
    parser.add_argument("--split", choices=("right", "left", "above", "below"), default="right")
    parser.add_argument("--ratio", type=int, default=50)
    parser.add_argument("--pi", help="Pi executable override")
    parser.add_argument("--node", help="Node executable override")
    parser.add_argument("--rex", help="Rex executable override")
    parser.add_argument("--orb", help="orb executable override (sandbox mode)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sandbox", dest="sandbox", action="store_true", default=None,
                       help="run Pi in the OrbStack VM (default; see REX_TEAM_SANDBOX)")
    group.add_argument("--no-sandbox", dest="sandbox", action="store_false",
                       help="run Pi directly on the host (needs --reason)")
    parser.add_argument("--reason", help="why the sandbox is off (required with --no-sandbox)")
    args = parser.parse_args()
    if not 1 <= args.ratio <= 99:
        parser.error("ratio must be between 1 and 99")
    try:
        enabled, args.reason = sandbox.resolve_mode(args.sandbox, args.reason)
        args.sandbox = enabled
        return launch(args)
    except (LaunchError, OSError, ValueError) as error:
        parser.exit(2, f"error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
