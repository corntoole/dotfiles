"""PreToolUse hook: rex and lead-vm must run alone.

Only the plain form `rex ...` or `lead-vm ...` runs outside the lead sandbox. A
pipe, `;`, `&&`, `$( )` or a full path keeps the command inside, where it fails
with a confusing error. This hook gives a clear one first.

It helps the lead. It is not a security control, so it lets through anything
that it cannot read.
"""

import json
import os
import re
import sys

TOOLS = ("rex", "lead-vm")
# Words that can stand before the program that runs.
PREFIXES = {"env", "command", "exec", "nohup", "time", "timeout", "sudo", "xargs",
            "if", "then", "elif", "else", "while", "until", "do", "!", "{"}
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC = re.compile(r"(?<!<)<<(?!<)(-?)\s*\\?(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def strip_heredocs(command):
    """Drop heredoc bodies: they are data, not commands."""
    lines, waiting = [], []
    for line in command.split("\n"):
        if waiting:
            dash, word = waiting[0]
            if (line.lstrip("\t") if dash else line) == word:
                waiting.pop(0)
            continue
        lines.append(line)
        waiting += [(m.group(1), m.group(3)) for m in HEREDOC.finditer(line)]
    return "\n".join(lines)


def scan(command):
    """Return (segments, joined): the words of each simple command.

    joined is True if a shell operator or a substitution is present.
    """
    segments, words, word = [], [], None
    quote, joined, i = None, False, 0

    def end_word():
        nonlocal word
        if word is not None:
            words.append(word)
        word = None

    def end_segment():
        nonlocal words
        end_word()
        if words:
            segments.append(words)
        words = []

    while i < len(command):
        c = command[i]
        if quote == "'":
            if c == "'":
                quote = None
            else:
                word += c
        elif c == "\\":
            following = command[i + 1 : i + 2]
            if following != "\n":
                word = (word or "") + following
            i += 1
        elif c == "`" or command.startswith("$(", i):
            joined = True
            # Read the inside as its own command.
            start = i + (1 if c == "`" else 2)
            if c == "`":
                end = command.find("`", start)
                end = len(command) if end < 0 else end
            else:
                depth, end = 1, start
                while end < len(command):
                    depth += {"(": 1, ")": -1}.get(command[end], 0)
                    if not depth:
                        break
                    end += 1
            segments += scan(command[start:end])[0]
            word = (word or "") + "$"
            i = end
        elif quote == '"':
            if c == '"':
                quote = None
            else:
                word += c
        elif c in "'\"":
            quote, word = c, word or ""
        elif c == "#" and word is None:
            end = command.find("\n", i)
            i = len(command) if end < 0 else end
            continue
        elif c in " \t":
            end_word()
        elif c == "&" and (command[i - 1 : i] in (">", "<") or command[i + 1 : i + 2] == ">"):
            word = (word or "") + c  # 2>&1, &>file
        elif c in "|;&\n()":
            joined = joined or c != "\n"
            end_segment()
        else:
            word = (word or "") + c
        i += 1
    end_segment()
    return segments, joined


def program(words):
    """Return the word that names the program of one simple command."""
    wrapped = False
    for word in words:
        if ASSIGNMENT.match(word):
            continue
        if word in PREFIXES:
            wrapped = True
            continue
        if wrapped and (word.startswith("-") or re.fullmatch(r"[0-9.]+[smhd]?", word)):
            continue
        return word
    return ""


def problem(command):
    """Return the text to show, or None if the command is allowed."""
    segments, joined = scan(strip_heredocs(command))
    for words in segments:
        name = os.path.basename(program(words))
        if name not in TOOLS:
            continue
        if len(segments) == 1 and not joined and words[0] == name:
            return None
        return (
            f"{name}: run it alone, as `{name} ...`. No pipe, `;`, `&&`, `$( )`, "
            "variable or wrapper before it, or full path: only the plain form "
            "runs outside the sandbox. Use one Bash call for each command."
        )
    return None


def main():
    if os.environ.get("REX_TEAM_MODE") == "vm-lead":
        return 0  # no Mac sandbox in the VM
    try:
        message = problem(json.load(sys.stdin)["tool_input"]["command"])
    except Exception:
        return 0
    if message:
        print(message, file=sys.stderr)
        return 2  # reject the tool call; stderr goes to the model
    return 0


if __name__ == "__main__":
    sys.exit(main())
