#!/usr/bin/env python3
"""Launch a Claude Code worker pane in Rex with scoped permissions."""

import argparse
import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

import sandbox

DEFAULT_WORKER_RESULT = Path(__file__).with_name("worker_result.py")

READ_ONLY_ALLOW = [
    "Bash(jj diff:*)",
    "Bash(jj log:*)",
    "Bash(jj show:*)",
    "Bash(jj status:*)",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    "Bash(git show:*)",
]


def build_settings(result_path, worker_result_path, read_only, python="python3"):
    """Return the --settings JSON object for the Claude worker pane."""
    additional = [str(Path(result_path).expanduser().resolve().parent)]
    # -I: ignore PYTHON* env and the script dir on sys.path (no planted modules).
    allow = [f"Bash({python} -I {Path(worker_result_path).resolve()} publish:*)"]
    if read_only:
        allow.extend(READ_ONLY_ALLOW)
    return {"permissions": {"additionalDirectories": additional, "allow": allow}}


def build_argv(claude, model, effort, settings, prompt, workspace=None):
    """Worker argv. Host workers load only user settings plus --settings: a lead
    session can write project files (.claude/settings*.json, .mcp.json) in the
    workspace, so project and local tiers must not load hooks or grants. Git
    discovery stops at the workspace parent, so a planted parent .git is not used."""
    argv = []
    if workspace is not None:
        ceiling = str(Path(workspace).expanduser().resolve().parent)
        argv += ["/usr/bin/env", f"GIT_CEILING_DIRECTORIES={ceiling}"]
    return argv + [
        str(claude),
        "--setting-sources", "user",
        "--model", model,
        "--effort", effort,
        "--settings", json.dumps(settings),
        "--", prompt,
    ]


def vm_lead_pane(model, effort, result, prompt, workspace, read_only):
    """Pane argv when the lead runs in the VM: the pane runs as agent, so
    `claude` resolves in agent's login PATH, and the publish script is the
    run-dir copy that `worker_result.py prepare` made (agent can read it; the
    lead's skill copy in /home/lead is not readable by agent)."""
    run_dir = Path(result).parent
    publisher = run_dir / "worker_result.py"
    settings = build_settings(result, publisher, read_only)
    argv = build_argv("claude", model, effort, settings, prompt, workspace)
    return [sandbox.VM_BASH, "-lc", shlex.join(argv)]


JUDGE_TOOLS = ["Read", "Grep", "Glob"]
# Root-owned Claude Code in the VM (sandbox-install-claude); never the
# judge-writable ~/.npm-global copy (review C5 M2).
SYSTEM_CLAUDE = "/opt/claude-code/bin/claude"
# Judge panes call system tools by absolute path: judge PATH entries are not
# trusted (review C6 m2).
SYSTEM_BIN = "/run/current-system/sw/bin"
JUDGE_PYTHON = f"{SYSTEM_BIN}/python3"
# Fixed PATH of root-owned folders, the same as lead.nix fixedPath (review C7
# m1). The judge Claude gets it, not the PATH from the profile.
JUDGE_PATH = f"/run/wrappers/bin:{SYSTEM_BIN}:/opt/orbstack-guest/bin"
# The pane starts from an empty environment (review C8 m2): /etc/profile then
# sets the judge env (extraInit runs, because __NIXOS_SET_ENVIRONMENT_DONE is
# not inherited). Same values as lead.nix users.users.judge.
JUDGE_ENV = ["HOME=/home/judge", "USER=judge", "LOGNAME=judge"]


def judge_pane(model, effort, result, prompt, workspace, publisher):
    """vm-lead judge pane (review C4 M2): runs as `judge` through the judge
    Rex server. Claude runs in print mode (no trust prompt, no permission
    prompts: only read tools and the publish command are allowed). The pane
    creates the result dir (the lead cannot write the judge dir).

    Review C5 M1/m9: bash runs with --noprofile --norc and loads only the
    root-owned /etc/profile, so judge-writable dotfiles never run; publish
    may write only WORKER_RESULT_PATH; no MCP servers (--strict-mcp-config).
    Review C6 m2: mkdir and the publish python3 by absolute path.
    Review C7 M1/m1: auto memory off and a fixed PATH, set here also when
    the profile did not run extraInit.
    Review C8 m2: env -i, so no inherited variable reaches the judge."""
    run_dir = Path(result).parent
    settings = build_settings(result, publisher, read_only=False, python=JUDGE_PYTHON)
    rule = settings["permissions"]["allow"][0]
    argv = ["/usr/bin/env", f"GIT_CEILING_DIRECTORIES={Path(workspace).parent}",
            f"WORKER_RESULT_PATH={result}", f"PATH={JUDGE_PATH}",
            "CLAUDE_CODE_DISABLE_AUTO_MEMORY=1",
            SYSTEM_CLAUDE, "-p", "--strict-mcp-config", "--setting-sources", "user",
            "--model", model, "--effort", effort,
            "--settings", json.dumps(settings),
            "--allowedTools", ",".join([*JUDGE_TOOLS, rule]),
            "--", prompt]
    script = (f". /etc/profile && umask 027 && {SYSTEM_BIN}/mkdir -m 2750 {shlex.quote(str(run_dir))} && "
              f"cd {shlex.quote(str(workspace))} && exec {shlex.join(argv)}")
    return ["/usr/bin/env", "-i", *JUDGE_ENV, sandbox.VM_BASH, "--noprofile", "--norc", "-c", script]


def check_judge_paths(result, workspace, publisher):
    """Return an error text, or None."""
    review = sandbox.review_dir().resolve()
    results = sandbox.result_dir().resolve()
    workspace = Path(workspace).resolve()
    result = Path(result)
    if review not in workspace.parents:
        return f"--workspace must be below {review}"
    if (not result.is_absolute() or result.name != "result.md"
            or result.parent.parent != results or os.path.lexists(result.parent)
            or not re.fullmatch(r"judge-[a-z0-9][a-z0-9-]{0,47}-[0-9a-f]{12}", result.parent.name)):
        return "--result must be the new path from worker_result.py prepare --judge"
    if Path.home().resolve() in Path(publisher).resolve().parents:
        return "the skill must run from its root-owned copy (/etc/lead/skills), not from the lead home"
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--effort", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--session", default=os.environ.get("REX_SESSION"))
    parser.add_argument("--anchor", default=os.environ.get("REX_BLOCK"))
    parser.add_argument("--split", default="right", choices=("right", "left", "above", "below"))
    parser.add_argument("--ratio", type=int, default=50)
    parser.add_argument("--rex", default="rex")
    parser.add_argument("--claude", default="claude")
    parser.add_argument("--result", required=True, help="absolute worker result path")
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--read-only", action="store_true", help="judge worker: read-only tools")
    parser.add_argument("--judge", action="store_true",
                        help="vm-lead: review judge as user judge (print mode, read tools only)")
    parser.add_argument("--dry-run", action="store_true", help="print the argv as JSON and exit")
    args = parser.parse_args()

    search_path = os.environ.get("PATH", "")
    rex = shutil.which(args.rex, path=search_path) or (
        args.rex if os.path.isfile(args.rex) and os.access(args.rex, os.X_OK) else None
    )
    if not rex:
        parser.exit(2, f"error: rex executable not found on PATH: {args.rex}\n")
    prompt = Path(args.prompt_file).read_text(encoding="utf-8")
    server = None
    if args.judge:
        if not sandbox.vm_lead():
            parser.exit(2, "error: --judge needs REX_TEAM_MODE=vm-lead\n")
        publisher = DEFAULT_WORKER_RESULT.resolve()
        problem = check_judge_paths(args.result, args.workspace, publisher)
        if problem:
            parser.exit(2, f"error: {problem}\n")
        try:
            sandbox.require_vm_rex()
            server = sandbox.judge_server()
            if not args.dry_run:
                args.session, args.anchor = sandbox.team_session(
                    rex, server=server, cwd=sandbox.review_dir())
            else:
                args.session, args.anchor = "SESSION", "ANCHOR"
        except sandbox.RexError as error:
            parser.exit(2, f"error: {error}\n")
        argv = judge_pane(args.model, args.effort, args.result, prompt, args.workspace, publisher)
    elif sandbox.vm_lead():
        if not Path(args.result).is_absolute() or not sandbox.under_root(args.result, sandbox.host_root()):
            parser.exit(2, f"error: in vm-lead mode --result must be under {sandbox.host_root()}\n")
        if not (Path(args.result).parent / "worker_result.py").is_file():
            parser.exit(2, "error: run worker_result.py prepare (sandbox mode) first\n")
        if not args.session or not args.anchor:
            if args.dry_run:
                args.session, args.anchor = args.session or "SESSION", args.anchor or "ANCHOR"
            else:
                try:
                    sandbox.require_vm_rex()
                    args.session, args.anchor = sandbox.team_session(rex)
                except sandbox.RexError as error:
                    parser.exit(2, f"error: {error}\n")
        argv = vm_lead_pane(args.model, args.effort, args.result, prompt, args.workspace,
                            args.read_only)
    else:
        claude = shutil.which(args.claude, path=search_path) or (
            args.claude if os.path.isfile(args.claude) and os.access(args.claude, os.X_OK) else None
        )
        if not claude:
            parser.exit(2, f"error: claude executable not found on PATH: {args.claude}\n")
        if not args.session:
            parser.exit(2, "error: provide --session or set REX_SESSION\n")
        if not args.anchor:
            parser.exit(2, "error: provide --anchor or set REX_BLOCK\n")
        settings = build_settings(args.result, DEFAULT_WORKER_RESULT, args.read_only)
        argv = build_argv(claude, args.model, args.effort, settings, prompt, args.workspace)

    if sandbox.vm_lead() and not args.dry_run:
        try:
            sandbox.require_vm_rex()
        except sandbox.RexError as error:
            parser.exit(2, f"error: {error}\n")
    command = [
        *sandbox.rex_base(rex, server), "split",
        "-s", args.session,
        "-b", args.anchor,
        "--split", args.split,
        "--ratio", str(args.ratio),
        "--label", args.label,
        "--focus=false",
        "-c", args.workspace,
        "--json",
        "--shell=none",
        "--", *argv,
    ]
    if args.dry_run:
        print(json.dumps(command))
        return 0

    import subprocess

    completed = subprocess.run(command, check=False)
    if completed.returncode != 0:
        return completed.returncode
    print("note: Claude Code may show a folder trust prompt in this pane; "
          "the user must answer it (the lead must not).", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
