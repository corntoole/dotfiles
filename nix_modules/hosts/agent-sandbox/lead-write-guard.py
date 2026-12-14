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
import unicodedata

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


# Known tools and their required path field.
TOOL_FIELD = {"Write": "file_path", "Edit": "file_path",
              "MultiEdit": "file_path", "NotebookEdit": "notebook_path"}
PATH_KEYS = {"path", "file", "filename", "paths", "file_paths"}
VCS_DIRS = {".git", ".jj"}


def fold(s):
    """Casefolded forms of S under NFC and NFKC."""
    nfc = unicodedata.normalize("NFC", s).casefold()
    nfkc = unicodedata.normalize("NFKC", s).casefold()
    return {nfc, nfkc, unicodedata.normalize("NFKC", nfc).casefold()}


def has_vcs_component(path):
    for part in path.split("/"):
        if fold(part) & VCS_DIRS:
            return True
    return False


def is_path_key(k):
    k = k.casefold() if isinstance(k, str) else ""
    return k in PATH_KEYS or k.endswith("path")


def nested_has_path_key(v):
    if isinstance(v, dict):
        return any(is_path_key(k) or nested_has_path_key(x) for k, x in v.items())
    if isinstance(v, list):
        return any(nested_has_path_key(x) for x in v)
    return False


def collect_paths(data):
    """Return every raw path in the tool input; ValueError on unknown shape."""
    ti = data.get("tool_input")
    if not isinstance(ti, dict):
        raise ValueError("no tool_input")
    tool = data.get("tool_name")
    if tool not in TOOL_FIELD:
        raise ValueError("unknown tool")
    if TOOL_FIELD[tool] not in ti:
        raise ValueError("no path field")
    raws = []
    for k, v in ti.items():
        if is_path_key(k):
            items = v if isinstance(v, list) and v else [v]
            for x in items:
                if not isinstance(x, str) or not x:
                    raise ValueError("bad path field " + str(k))
                raws.append(x)
        elif nested_has_path_key(v):
            raise ValueError("nested path field in " + str(k))
    if not raws:
        raise ValueError("no path field")
    return raws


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
    if has_vcs_component(path):
        return ".git or .jj folder"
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
        resolved = [(r, resolve(r, data.get("cwd"))) for r in collect_paths(data)]
    except (ValueError, OSError, RecursionError) as e:
        sys.stderr.write("denied by managed write guard: cannot check target (%s)\n" % e)
        return 2
    for raw, (lexical, real) in resolved:
        if has_vcs_component(raw):
            sys.stderr.write(reason(raw, ".git or .jj folder") + "\n")
            return 2
        for p in (lexical, real):
            why = check(p)
            if why:
                sys.stderr.write(reason(p, why) +
                                 ("" if lexical == real else " (target %s)" % real) + "\n")
                return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
