"""Run: /usr/bin/python3 -B dot_config/claude/tests/test_rex_alone.py"""

import json
import os
import pathlib
import subprocess
import sys
import unittest

HOOKS = pathlib.Path(__file__).resolve().parents[1] / "lead-plugin" / "hooks"

ALLOWED = [
    "rex",
    "rex ls",
    'rex session rename "fix-rex"',
    'rex send %1 "a && b; c | d (e)"',
    "rex send %1 'run `this` and $(that)'",
    "rex run -- bash -c 'echo a && echo b'",
    "rex capture %1 2>&1",
    "rex capture %1 &>out.txt",
    "rex send %1 a \\; b",
    "rex send %1 \\\n  more",
    "rex ls  # then; check",
    "lead-vm -w /work/x -- pytest -q",
    "lead-vm -- bash -c 'cd a && make'",
    "grep -n rex notes.md | head",
    "echo 'x; rex ls'",
    "ls ~/lead-work/rex && cat rex.md",
    "cat > brief.md <<EOF\nrex send the result; then stop\nEOF",
    "cat <<-'END' > b\n\trex ls | cat\n\tEND\necho done",
]

REJECTED = [
    "rex capture %1 | tail -5",
    "rex ls; rex ls",
    "cd /tmp && rex ls",
    "rex ls || true",
    "rex ls &",
    "rex ls\necho done",
    "echo $(rex ls)",
    'echo "$(rex ls)"',
    "x=`rex ls`",
    'rex send %1 "$(cat brief.md)"',
    "(rex ls)",
    "/usr/local/bin/rex ls",
    '"$REX_BIN_DIR/rex" ls',
    "FOO=1 rex ls",
    "timeout 10 rex capture %1",
    "if rex ls; then echo y; fi",
    "lead-vm -- ls | head",
    "cd ~/agent-work && lead-vm -- ls",
    "cat <<EOF\ntext\nEOF\nrex ls",
]


def run(payload, env=None):
    return subprocess.run(
        [sys.executable, "-I", str(HOOKS / "rex_alone.py")],
        input=payload, capture_output=True, text=True,
        env={**os.environ, "REX_TEAM_MODE": "", **(env or {})},
    )


def bash(command):
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


class RexAlone(unittest.TestCase):
    def test_allowed(self):
        for command in ALLOWED:
            with self.subTest(command=command):
                result = run(bash(command))
                self.assertEqual((result.returncode, result.stderr), (0, ""))

    def test_rejected(self):
        for command in REJECTED:
            with self.subTest(command=command):
                result = run(bash(command))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("run it alone", result.stderr)

    def test_vm_lead_is_not_checked(self):
        result = run(bash("rex ls | cat"), {"REX_TEAM_MODE": "vm-lead"})
        self.assertEqual(result.returncode, 0)

    def test_bad_input_passes(self):
        for payload in ("", "not json", "{}", bash(None)):
            with self.subTest(payload=payload):
                self.assertEqual(run(payload).returncode, 0)

    def test_hook_config_names_the_script(self):
        config = json.loads((HOOKS / "hooks.json").read_text())
        command = config["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
        self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/rex_alone.py", command)


if __name__ == "__main__":
    unittest.main()
