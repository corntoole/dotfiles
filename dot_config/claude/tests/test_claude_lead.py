import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest


CLAUDE_DIR = Path(__file__).resolve().parents[1]
SETTINGS = CLAUDE_DIR / "lead-sandbox-settings.json"


class ClaudeLeadTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.home = root / "test home"
        bindir = root / "bin"
        bindir.mkdir()
        self.settings = self.home / ".config/claude/lead-sandbox-settings.json"
        self.settings.parent.mkdir(parents=True)
        shutil.copyfile(SETTINGS, self.settings)
        self.plugin = self.settings.parent / "lead-plugin"
        self.rules = self.home / "Projects/personal/corntoole/atelier/AGENTS.md"
        for path, content in (
            (self.plugin / ".claude-plugin/plugin.json", '{}'),
            (self.plugin / "skills/rex-team/SKILL.md", "# Test skill\n"),
            (self.rules, "# Test rules\n"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")

        (bindir / "python3").symlink_to(sys.executable)
        stub = bindir / "claude"
        stub.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "print(json.dumps(dict(env=dict(os.environ), argv=sys.argv[1:], cwd=os.getcwd())))\n",
            encoding="utf-8",
        )
        stub.chmod(0o700)
        self.launcher = CLAUDE_DIR / "claude-lead"
        if not Path("/usr/bin/python3").exists():
            source = self.launcher.read_text(encoding="utf-8")
            self.launcher = root / "claude-lead"
            self.launcher.write_text(
                source.replace("/usr/bin/python3", shlex.quote(sys.executable)),
                encoding="utf-8",
            )
            self.launcher.chmod(0o700)
        path = os.pathsep.join((str(bindir), os.defpath, os.environ.get("PATH", os.defpath)))
        self.env = {"HOME": str(self.home), "PATH": path}

    def launch(self, *args, extra=None):
        return subprocess.run(
            [str(self.launcher), *args],
            env={**self.env, **(extra or {})},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def output(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_allowed_variables_and_arguments_pass_exactly(self):
        allowed = dict.fromkeys(
            "USER LOGNAME SHELL TERM COLORTERM TERM_PROGRAM TERM_PROGRAM_VERSION "
            "TERMINFO TERMINFO_DIRS LANG TMPDIR EDITOR VISUAL PAGER NIX_SSL_CERT_FILE "
            "SSL_CERT_FILE NODE_EXTRA_CA_CERTS NIX_PROFILES NIX_USER_PROFILE_DIR "
            "__CF_USER_TEXT_ENCODING CLAUDE_CODE_SUBAGENT_MODEL".split(),
            "fixture value",
        )
        # Keep runtime settings valid for the stub as well as the launcher.
        # macOS Python rewrites __CF_USER_TEXT_ENCODING if its uid is not the user's.
        allowed.update(
            LANG="C", LC_ALL="C", LC_CTYPE="C",
            __CF_USER_TEXT_ENCODING=f"0x{os.getuid():X}:0x0:0x0",
            LC_TEST="first\nsecond\n", XDG_TEST="two words", REX_TEST="", ATUIN_TEST=" a\tb ",
        )
        args = ("-p", "--", "words with spaces", "", "line 1\nline 2", "*?")
        result = self.launch(*args, extra=allowed)
        data = self.output(result)
        self.assertEqual(result.stderr, "")
        for name, value in {**self.env, **allowed}.items():
            if name == "PATH":
                self.assertTrue(data["env"][name].endswith(os.pathsep + value))
                self.assertIn("Rex Server.app/Contents/MacOS", data["env"][name])
            else:
                self.assertEqual(data["env"].get(name), value, name)
        self.assertEqual(data["cwd"], str(self.home / "lead-work/.lead-cwd"))
        self.assertEqual(data["argv"], [
            "--setting-sources", "user", "--settings", str(self.settings),
            "--plugin-dir", str(self.plugin), "--append-system-prompt-file", str(self.rules),
            *args,
        ])

    def install_optchat_helper(self, parts=None):
        helper = self.home / ".local/bin/optchat-claude"
        helper.parent.mkdir(parents=True)
        helper.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys\n"
            "assert sys.argv[1:] == ['--print-parts']\n"
            "assert 'FAKE_TOKEN' not in os.environ\n"
            + ("sys.exit(1)\n" if parts is None else f"print({json.dumps(parts)!r})\n"),
            encoding="utf-8",
        )
        helper.chmod(0o700)

    def test_optchat_after_separator_is_passed_through_without_enabling_it(self):
        data = self.output(self.launch("--", "--optchat"))
        self.assertEqual(data["argv"], [
            "--setting-sources", "user", "--settings", str(self.settings),
            "--plugin-dir", str(self.plugin), "--append-system-prompt-file", str(self.rules),
            "--", "--optchat",
        ])

    def test_optchat_appends_hooks_and_preserves_sandbox_settings(self):
        original = json.loads(self.settings.read_text(encoding="utf-8"))
        existing_hook = {"hooks": [{"type": "command", "command": "existing"}]}
        new_hook = {"hooks": [{"type": "command", "command": "optchat"}]}
        original["hooks"] = {"SessionStart": [existing_hook], "Stop": [existing_hook]}
        original_text = json.dumps(original)
        self.settings.write_text(original_text, encoding="utf-8")
        servers = {"optchat": {"command": "optchat-claude"}}
        instructions = "Use optchat.\nSecond line.\n"
        self.install_optchat_helper({
            "mcpServers": servers,
            "hooks": {"SessionStart": [new_hook], "SessionEnd": [new_hook]},
            "instructions": instructions,
        })
        args = self.output(self.launch("-p", "--optchat", "--", "--optchat", extra={"FAKE_TOKEN": "dummy"}))["argv"]
        self.assertEqual(json.loads(args[args.index("--settings") + 1]), {
            **original, "hooks": {
                "SessionStart": [existing_hook, new_hook], "Stop": [existing_hook], "SessionEnd": [new_hook],
            },
        })
        self.assertEqual(self.settings.read_text(encoding="utf-8"), original_text)
        mcp = args.index("--mcp-config")
        self.assertEqual(json.loads(args[mcp + 1]), {"mcpServers": servers})
        self.assertTrue(args[mcp + 2].startswith("--"))
        self.assertNotIn("--append-system-prompt-file", args)
        self.assertEqual(args.count("--append-system-prompt"), 1)
        prompt = args[args.index("--append-system-prompt") + 1]
        self.assertTrue(prompt.startswith(self.rules.read_text(encoding="utf-8")))
        self.assertTrue(prompt.endswith(instructions))
        self.assertEqual(args[args.index("--system-prompt-snapshot") + 1], "off")
        self.assertEqual(args[-3:], ["-p", "--", "--optchat"])
        self.assertEqual(args.count("--optchat"), 1)

    def test_optchat_helper_failure_stops_launch(self):
        self.install_optchat_helper()
        result = self.launch("--optchat")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("optchat-claude --print-parts", result.stderr)

    def test_policy_path_rules_are_not_anchored_at_the_settings_file(self):
        # In Read and Edit rules "/x" is relative to the settings source; "//x" is absolute.
        policy = Path(__file__).resolve().parents[1] / "lead-sandbox-settings.json"
        permissions = json.loads(policy.read_text(encoding="utf-8"))["permissions"]
        for rules in permissions.values():
            if isinstance(rules, list):
                for rule in rules:
                    self.assertNotRegex(rule, r"^(Read|Edit)\(/(?!/)")

    def test_secret_names_reported_but_values_never_leave(self):
        names = """
            FAKE_TOKEN REX_FAKE_TOKEN XDG_fake_toKen_file ATUIN_SECRET_SETTING
            XDG_PASSWORD_FILE XDG_PASSWD_FILE XDG_CREDENTIALS_FILE
            REX_APIKEY_PATH REX_API_KEY_PATH REX_ACCESS_KEY_PATH REX_PRIVATE_KEY_PATH
            LC_GENERIC_KEY REX_FORGE_PAT ATUIN_EXTRA_AUTH
        """.split()
        quiet = ["STARSHIP_SESSION_KEY", "OSC7577_TOKEN"]
        extra = {name: f"dummy-value-{i:02d}" for i, name in enumerate(names + quiet)}
        result = self.launch(extra=extra)
        env = self.output(result)["env"]
        lines = result.stderr.splitlines()
        self.assertEqual(len(lines), 1, result.stderr)
        self.assertCountEqual(lines[0].split(":", 2)[-1].split(), names)
        for name, value in extra.items():
            self.assertNotIn(name, env)
            self.assertNotIn(value, result.stdout + result.stderr)
        for name in quiet:
            self.assertNotIn(name, result.stderr)

    def test_terminal_waits_for_enter_only_after_a_dropped_secret(self):
        for extra, waits in (({"FAKE_TOKEN": "dummy"}, True), ({}, False)):
            with self.subTest(waits=waits):
                leader, follower = os.openpty()
                self.addCleanup(os.close, leader)
                process = subprocess.Popen(
                    [str(self.launcher)], env={**self.env, **extra},
                    stdin=follower, stdout=subprocess.PIPE, stderr=follower,
                )
                os.close(follower)
                try:
                    if waits:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            process.wait(timeout=2)
                        os.write(leader, b"\n")
                    stdout, _ = process.communicate(timeout=10)
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
                self.assertEqual(process.returncode, 0)
                self.assertNotIn("FAKE_TOKEN", json.loads(stdout)["env"])

    def test_no_secrets_is_silent_and_other_variables_are_absent(self):
        excluded = dict.fromkeys(
            "CLAUDE_CONFIG_DIR SSH_AUTH_SOCK GPG_TTY GOPRIVATE OTHER rex_test".split(),
            "not forwarded",
        )
        functions = {
            "BASH_FUNC_fixture%%": "() { :; }",
            "BASH_FUNC_fixture()": "() { :; }",
        }
        for extra in (excluded, {**excluded, "STARSHIP_SESSION_KEY": "quiet", "OSC7577_TOKEN": "quiet"}):
            with self.subTest(extra=extra):
                result = self.launch(extra={**extra, **functions})
                env = self.output(result)["env"]
                self.assertFalse(env.keys() & extra.keys())
                self.assertFalse(any(name.startswith("BASH_FUNC_") for name in env))
                self.assertNotIn("EDITOR", env)  # allowlisted but unset
                self.assertEqual(result.stderr, "")

    def test_policy_override_flags_are_refused(self):
        with_value = """
            --settings --setting-sources --add-dir --permission-mode --allowedTools
            --allowed-tools --mcp-config --plugin-dir --agents --system-prompt
            --system-prompt-file --system-prompt-snapshot
            --append-system-prompt --append-system-prompt-file
        """.split()
        flags = [*with_value, *(f"{flag}=fixture" for flag in with_value),
                 "--dangerously-skip-permissions", "--allow-dangerously-skip-permissions"]
        for flag in flags:
            with self.subTest(flag=flag):
                result = self.launch(flag)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn(f"refusing {flag} ", result.stderr)


class LeadPolicyTest(unittest.TestCase):
    def test_credential_read_denies(self):
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
        denied = settings["permissions"]["deny"]
        denied_in_bash = settings["sandbox"]["filesystem"]["denyRead"]
        for path in (
            "~/.config/git/**", "~/.pi-sandbox/**", "~/.azure/**", "~/.okta/**",
            "~/.vault-token", "~/.terraform.d/**", "~/.terraformrc",
        ):
            self.assertEqual(denied.count(f"Read({path})"), 1, path)
        names = """
            .env .env.* id_rsa id_ed25519 id_ecdsa .npmrc .netrc .pypirc auth.json
            credentials.json *.key *.p12 *.pfx *-key.pem *_key.pem privkey.pem
        """.split()
        for root in ("~/Projects", "~/lead-work", "~/agent-work"):
            for name in names:
                path = f"{root}/**/{name}"
                self.assertEqual(denied.count(f"Read({path})"), 1, path)
                self.assertEqual(denied_in_bash.count(path), 1, path)
        self.assertFalse(any(rule.endswith("/*.pem)") for rule in denied))
        self.assertFalse(any(rule.endswith("/*.pem") for rule in denied_in_bash))


if __name__ == "__main__":
    unittest.main()
