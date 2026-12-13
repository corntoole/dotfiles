#!/usr/bin/env python3
"""Reset a Pi pane with explicit settings and report provider readiness."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import re
import shlex
import sys
import time

import rexio
import sandbox
import worker_result
from rex_pi import executable


class ReadinessError(RuntimeError):
    pass


def _run(runner, command, **kwargs):
    try:
        return runner(command, **kwargs)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise ReadinessError(f"command failed: {command[0]} {command[1]}: {error}") from error


def auth_check(pi, model, provider, runner, orb=None, rex=None, session=None):
    """Check auth with host pi, through the VM when orb is given, or as agent
    through `rex run` in vm-lead mode."""
    command = [str(pi), "auth", "check", "--json", "--no-refresh"]
    command.extend(["--provider", provider] if provider else ["--model", model])
    if sandbox.vm_lead() and rex is not None:
        try:
            code, output = sandbox.vm_run(
                rex, " ".join(shlex.quote(part) for part in ["pi", *command[1:]]),
                session=session, timeout=60, runner=runner,
            )
        except sandbox.RexError as error:
            raise ReadinessError(f"pi auth check failed: {error}") from error
        try:
            result = json.loads(output)
        except json.JSONDecodeError as error:
            raise ReadinessError("pi auth check returned invalid JSON") from error
        return result.get("status", "unknown"), result.get("provider", provider)
    if orb:
        command = sandbox.orb_argv(
            orb, sandbox.VM_ROOT, " ".join(shlex.quote(part) for part in ["pi", *command[1:]])
        )
    completed = _run(runner, command, capture_output=True, text=True, check=False, timeout=15)
    try:
        result = json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise ReadinessError("pi auth check returned invalid JSON") from error
    return result.get("status", "unknown"), result.get("provider", provider)


def _io(function, *args):
    try:
        return function(*args)
    except rexio.RexIOError as error:
        raise ReadinessError(str(error)) from error


def send(runner, rex, session, pane, text):
    _io(rexio.send, runner, rex, session, pane, text)


def key(runner, rex, session, pane, name="enter"):
    _io(rexio.key, runner, rex, session, pane, name)


def capture(runner, rex, session, pane):
    return _io(rexio.capture, runner, rex, session, pane)


def status_matches(status_line, model, thinking):
    """Match either 'provider/model • thinking' or '(provider) model • thinking'."""
    expected = f"• {thinking}"
    if not status_line.rstrip().endswith(expected):
        return False
    head = status_line.rsplit("•", 1)[0].strip()
    def ends_with_token(text):
        # Match at the end of the line, after start-of-line or whitespace only.
        return head == text or head.endswith(" " + text)

    if ends_with_token(model):  # 'provider/model' form
        return True
    if "/" not in model:
        return False
    provider, name = model.rsplit("/", 1)
    # Pi hides the provider when only one is configured (seen in the sandbox VM).
    if ends_with_token(f"({provider}) {name}"):
        return True
    if not ends_with_token(name):
        return False
    # Reject when a different provider tag sits directly before the name.
    return re.search(r"\([^()\s]+\) " + re.escape(name) + r"$", head) is None


def reset_settings(runner, rex, session, pane, model, thinking, timeout=10):
    """Clear and restore settings, then verify the observable pane status."""
    for text, enters in (("/new", 1), (f"/model {model}", 2), (f"/thinking {thinking}", 2)):
        send(runner, rex, session, pane, text)
        for _ in range(enters):
            key(runner, rex, session, pane)
    deadline = time.monotonic() + timeout
    while True:
        if any(status_matches(line, model, thinking) for line in capture(runner, rex, session, pane).splitlines()[-20:]):
            return
        if time.monotonic() >= deadline:
            raise ReadinessError(
                f"pane settings were not verified: '{model} • {thinking}' "
                f"or '(provider) model • {thinking}'"
            )
        time.sleep(0.1)


def provider_failure(output):
    lowered = output.lower()
    if any(word in lowered for word in ("429", "rate limit", "capacity", "shared_pool")):
        return "capacity failed"
    if any(word in lowered for word in ("login", "not logged", "authentication")):
        return "authentication failed"
    return "no result yet"


def smoke(runner, rex, session, pane, workspace, timeout, use_sandbox=False, reason=None):
    dispatch = worker_result.prepare(
        f"readiness-{pane}", workspace, sandbox=use_sandbox, reason=reason
    )
    result_path = dispatch["result_path"]
    if use_sandbox:
        publisher = dispatch["publish_script_vm"]
        prompt_result = dispatch["result_path_vm"]
    else:
        publisher = Path(worker_result.__file__).resolve()
        prompt_result = result_path
    prompt = (
        "You are a subagent. Don't run memo. Synthetic readiness check only; do not inspect "
        f"or edit the repo. Run: python3 {publisher} publish --result '{prompt_result}' "
        "--status 'ready for review' --changes 'Synthetic provider readiness only' "
        "--checks 'Synthetic readiness prompt completed'. Then stop."
    )
    try:
        submitted = rexio.send_and_submit(runner, rex, session, pane, prompt)
    except rexio.RexIOError as error:
        raise ReadinessError(str(error)) from error
    if not submitted:
        print("warning: the smoke prompt may still be in the Pi input field", file=sys.stderr)
    result = worker_result.wait(result_path, timeout)
    if result["state"] == "ready for review":
        return "ready"
    return provider_failure(capture(runner, rex, session, pane))


def set_zoom(runner, rex, session, pane, on):
    _run(runner, [str(rex), "zoom", "-s", session, "-b", pane, "--on" if on else "--off"], check=True)


def get_zoom(runner, rex, session, pane):
    """Return True/False if `rex block inspect --json` reports zoom, else None.

    As of Rex on 2026-12-12 the inspect JSON has no zoom field, so this returns
    None and the caller restores zoom off.
    """
    try:
        completed = _run(
            runner,
            [str(rex), "block", "inspect", "-s", session, pane, "--json"],
            capture_output=True, text=True, check=True, timeout=10,
        )
        data = json.loads(completed.stdout)
    except (ReadinessError, TypeError, ValueError):
        return None
    pending = [data]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            for name in ("zoomed", "zoom", "is_zoomed"):
                if isinstance(item.get(name), bool):
                    return item[name]
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return None


def reset_readiness(args, runner=subprocess.run):
    search_path = os.environ.get("PATH", "")
    use_sandbox = sandbox.sandbox_enabled(getattr(args, "sandbox", None))
    reason = getattr(args, "reason", None)
    if use_sandbox and getattr(args, "pi", None):
        raise ReadinessError("--pi is not supported in sandbox mode (Pi runs inside the VM)")
    if not use_sandbox and sandbox.vm_lead():
        raise ReadinessError("--no-sandbox is not available in vm-lead mode (Pi runs as agent)")
    if not use_sandbox:
        reason = sandbox.opt_out(
            "rex_readiness.py", reason,
            {"pane": args.pane, "smoke": bool(args.smoke)}, what="this readiness check",
        )
    vm_lead = use_sandbox and sandbox.vm_lead()
    orb = executable(getattr(args, "orb", None), "orb", search_path) if use_sandbox and not vm_lead else None
    pi = "pi" if use_sandbox else executable(args.pi, "pi", search_path)
    rex = executable(args.rex, "rex", search_path)
    session = args.session or os.environ.get("REX_SESSION")
    if vm_lead:
        try:
            sandbox.require_vm_rex()
            if not session:
                session = sandbox.team_session(rex, runner)[0]
        except sandbox.RexError as error:
            raise ReadinessError(str(error)) from error
    if not session:
        raise ReadinessError("provide --session or set REX_SESSION")
    if args.smoke and not args.workspace:
        raise ReadinessError("--workspace is required with --smoke")

    authentication, provider = auth_check(pi, args.model, args.provider, runner, orb, rex, session)
    result = {
        "model": args.model,
        "thinking": args.thinking,
        "provider": provider,
        "authentication": authentication,
        "capacity": "unverified",
    }
    if authentication != "ready":
        result["state"] = "authentication failed"
        return result

    # Narrow panes truncate the status line; zoom while polling, then restore.
    prior_zoom = get_zoom(runner, rex, session, args.pane)
    set_zoom(runner, rex, session, args.pane, True)
    try:
        reset_settings(runner, rex, session, args.pane, args.model, args.thinking)
        result["settings"] = "verified"
        if not args.smoke:
            result["state"] = "reset verified"
            return result
        capacity = smoke(
            runner, rex, session, args.pane, args.workspace, args.timeout, use_sandbox, reason
        )
    finally:
        try:
            set_zoom(runner, rex, session, args.pane, bool(prior_zoom))
        except ReadinessError as error:
            message = f"could not restore zoom to {'on' if prior_zoom else 'off'}: {error}"
            print(f"warning: {message}", file=sys.stderr)
            result["warnings"] = [message]
    result["capacity"] = "ready" if capacity == "ready" else "unverified"
    result["state"] = "ready" if capacity == "ready" else capacity
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pane", required=True, help="existing Rex Pi block")
    parser.add_argument("--model", required=True)
    parser.add_argument("--thinking", required=True)
    parser.add_argument("--provider", help="provider for auth check; otherwise use --model")
    parser.add_argument("--session", help="Rex session; defaults to REX_SESSION")
    parser.add_argument("--smoke", action="store_true", help="send an opt-in synthetic prompt")
    parser.add_argument("--workspace", help="synthetic workspace for --smoke")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--pi", help="Pi executable override")
    parser.add_argument("--rex", help="Rex executable override")
    parser.add_argument("--orb", help="orb executable override (sandbox mode)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--sandbox", dest="sandbox", action="store_true", default=None,
                       help="check auth inside the OrbStack VM (default; see REX_TEAM_SANDBOX)")
    group.add_argument("--no-sandbox", dest="sandbox", action="store_false",
                       help="check auth on the host (needs --reason)")
    parser.add_argument("--reason", help="why the sandbox is off (required with --no-sandbox)")
    args = parser.parse_args()
    try:
        enabled, args.reason = sandbox.resolve_mode(args.sandbox, args.reason)
        args.sandbox = enabled
        result = reset_readiness(args)
    except (ReadinessError, OSError, ValueError) as error:
        parser.exit(2, f"error: {error}\n")
    print(json.dumps(result))
    return 0 if result["state"] in ("ready", "reset verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
