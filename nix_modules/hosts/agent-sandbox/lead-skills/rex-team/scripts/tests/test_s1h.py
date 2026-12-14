"""C10 S1: every symlink and gitlink is sensitive with its target; component
match; new sensitive names (review C9 M2, m2)."""

import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vm_workspace  # noqa: E402
from test_s1c import VmWorkspaceTests as _Base  # noqa: E402


class LinkTests(_Base):
    def collect(self):
        code, out, err = self.cli("collect", "--src", str(self.lead), "--name", "w1",
                                  "--out", str(self.out))
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def test_vm_claude_links(self):
        self.export()
        copy = self.root / "w1"
        (copy / "cfg").mkdir()
        (copy / "cfg" / "settings.txt").write_text("neutral\n")
        (copy / ".claude").symlink_to("cfg")
        (copy / "pkg" / ".Claude").symlink_to("../cfg")
        info = self.collect()
        self.assertIn(".claude -> cfg", info["sensitive"])
        self.assertIn("pkg/.Claude -> '../cfg'", info["sensitive"])
        kinds = {item["path"]: item["kind"] for item in info["rejected"]}
        self.assertEqual(kinds[".claude"], "symlink")  # still rejected

    def test_vm_neutral_link_and_gitlink(self):
        self.export()
        copy = self.root / "w1"
        (copy / "plain").symlink_to("a.txt")
        (copy / "sub" / ".git").mkdir(parents=True)
        (copy / "sub2" / ".jj").mkdir(parents=True)
        (copy / "sub2" / "f.txt").write_text("x\n")
        info = self.collect()
        self.assertIn("plain -> a.txt", info["sensitive"])
        self.assertIn("sub -> gitlink", info["sensitive"])
        self.assertIn("sub2 -> gitlink", info["sensitive"])

    def test_link_target_control_chars(self):
        # C10 S1b: the readlink text goes through show(), like the paths.
        self.export()
        copy = self.root / "w1"
        target = "a\x1b[2J\nb‮"
        (copy / "evil").symlink_to(target)
        info = self.collect()
        self.assertIn(f"evil -> {target!r}", info["sensitive"])
        for line in info["sensitive"]:
            self.assertTrue(line.isprintable(), repr(line))

    def test_lead_tracked_symlink_and_gitlink(self):
        (self.lead / ".claude").symlink_to("pkg")
        (self.lead / "nested" / ".git").mkdir(parents=True)
        (self.lead / "nested" / "n.txt").write_text("n\n")
        self.export()
        info = self.collect()
        self.assertIn(".claude -> pkg", info["sensitive"])
        self.assertIn("nested -> gitlink", info["sensitive"])


class NamesTests(unittest.TestCase):
    def test_component_alone(self):
        for rel in (".claude", "a/.Claude", ".VSCODE", "x/hooks", "nix_modules"):
            self.assertTrue(vm_workspace.is_sensitive(rel), rel)
        for rel in ("claude", "a/.claudex", "x/hooksy"):
            self.assertFalse(vm_workspace.is_sensitive(rel), rel)

    def test_new_names(self):
        for rel in ("nix_modules/hosts/x.md", "a.code-workspace", "d/x.Code-Workspace",
                    "conftest.py", "t/Conftest.py", "pyproject.toml", "setup.py", "build.rs",
                    "Cargo.toml", "crate/cargo.toml", "bunfig.toml", ".yarn/releases/y.cjs",
                    ".pnpmfile.cjs", "lefthook.yml", ".config/mise.toml", "eslint.config.js",
                    "w/eslint.config.mjs"):
            self.assertTrue(vm_workspace.is_sensitive(rel), rel)

    def test_c10_m6_names(self):
        for rel in ("tox.ini", "sub/Tox.ini", "noxfile.py", "setup.cfg", "vite.config.ts",
                    "web/Vite.config.mjs", "vitest.config.js", "jest.config.cjs",
                    "webpack.config.js", "e2e/playwright.config.ts", "Rakefile",
                    "rakefile", "Gemfile", "gems/GEMFILE", ".python-version",
                    "a/.Python-Version", ".nvmrc", "app/.NVMRC"):
            self.assertTrue(vm_workspace.is_sensitive(rel), rel)
        for rel in ("toxic.ini", "setup.cfg.md", "my-vite.config.ts.md", "gemfiles",
                    "docs/nvmrc.txt", "python-version"):
            self.assertFalse(vm_workspace.is_sensitive(rel), rel)

    def test_sensitive_is_plain_tuple_of_strings(self):
        self.assertIsInstance(vm_workspace.SENSITIVE, tuple)
        self.assertTrue(all(isinstance(p, str) for p in vm_workspace.SENSITIVE))


if __name__ == "__main__":
    unittest.main()
