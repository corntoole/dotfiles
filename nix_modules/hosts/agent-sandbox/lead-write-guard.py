"""Managed PreToolUse hook for the lead's Edit, Write, NotebookEdit, MultiEdit.

Reads the hook JSON on stdin, resolves the realpath of the target (for a path
that does not exist yet, the deepest existing parent; symlinks, including
dangling ones, are followed) and denies when the lexical path or the realpath
is under a denied path. Deny: exit 2 and a reason on stderr. Anything that
cannot be parsed or resolved is denied (fail closed). Keep the lists in step
with permissions.deny in lead.nix (review C9 m1).
"""
import json
import os
import sys

HOME = "/home/lead"

# Denied prefixes (path equal to it or below it).
DENY_PREFIXES = [
    "/work", "/proc", "/etc",
    HOME + "/.claude", HOME + "/.ssh", HOME + "/.config", HOME + "/.local",
]
# Denied file names anywhere (casefolded).
DENY_NAMES = {".mcp.json", "claude.local.md"}
# CLAUDE.md only directly in HOME (lead.nix: Edit(~/CLAUDE.md)).
DENY_EXACT = {HOME + "/CLAUDE.md"}
# Folder names denied at any depth (casefolded): .claude/settings*.json
# anywhere, and everything below .claude, .git, .jj inside HOME/repos or
# .claude anywhere under HOME.


def reason(path, why):
    return "denied by managed write guard: %s (%s)" % (path, why)


def check(path):
    """Return a reason string when PATH is denied, else None."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "root"
    if path in DENY_EXACT:
        return "steers the next session"
    for pre in DENY_PREFIXES:
        if path == pre or path.startswith(pre + "/"):
            return "under " + pre
    low = [p.casefold() for p in parts]
    if low[-1] in DENY_NAMES:
        return "name " + parts[-1]
    if low[-1] in ("settings.json", "settings.local.json") and len(low) > 1 \
            and low[-2] == ".claude":
        return "Claude settings"
    if path == HOME or path.startswith(HOME + "/"):
        rel = parts[2:]  # below /home/lead
        if rel and rel[0].startswith("."):
            return "dot entry in HOME"
        relow = [p.casefold() for p in rel]
        if ".claude" in relow:
            return ".claude folder in HOME"
        if relow[:1] == ["repos"] and (".git" in relow or ".jj" in relow):
            return ".git or .jj in repos"
    return None


def resolve(raw, cwd):
    if not isinstance(raw, str) or not raw or "\0" in raw:
        raise ValueError("bad path")
    if raw == "~" or raw.startswith("~/"):
        raw = HOME + raw[1:]
    if not raw.startswith("/"):
        if not isinstance(cwd, str) or not cwd.startswith("/"):
            raise ValueError("relative path without cwd")
        raw = cwd + "/" + raw
    lexical = os.path.normpath(raw)
    # Non-strict realpath follows links in every existing component and in a
    # dangling final link; the rest is joined as is (deepest existing parent).
    real = os.path.realpath(lexical)
    return lexical, real


def main():
    try:
        data = json.loads(sys.stdin.read())
        if not isinstance(data, dict):
            raise ValueError("not an object")
        ti = data.get("tool_input")
        if not isinstance(ti, dict):
            raise ValueError("no tool_input")
        raw = ti.get("file_path")
        if raw is None:
            raw = ti.get("notebook_path")
        lexical, real = resolve(raw, data.get("cwd"))
    except (ValueError, OSError, RecursionError) as e:
        sys.stderr.write("denied by managed write guard: cannot check target (%s)\n" % e)
        return 2
    for p in (lexical, real):
        why = check(p)
        if why:
            sys.stderr.write(reason(real if p == real else lexical, why) +
                             ("" if lexical == real else " (target %s)" % real) + "\n")
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
