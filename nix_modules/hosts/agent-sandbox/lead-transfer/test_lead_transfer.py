"""Tests for lead_export and lead_import (run in the VM: python3 -m unittest)."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lead_export  # noqa: E402
import lead_import  # noqa: E402

lead_import.SSH_KEYGEN = shutil.which("ssh-keygen") or "/usr/bin/ssh-keygen"
lead_import.LOGGER = "/nonexistent/logger"

GIT_ENV = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}


def sh(*argv, cwd=None):
    return subprocess.run(argv, cwd=cwd, check=True, capture_output=True, text=True, env=GIT_ENV).stdout


def keygen(path: Path) -> str:
    sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "test", "-f", str(path))
    return (path.with_suffix(".pub")).read_text().strip()


class Fixture:
    def __init__(self, root: Path, *, sign_commits: bool = True):
        self.root = root
        self.key = root / "keys/lead"
        self.key.parent.mkdir()
        pub = keygen(self.key)
        self.allowed = root / "allowed_signers"
        self.allowed.write_text(f'lead@agent-sandbox namespaces="git,lead-bundle" {pub}\n')
        # Main repo on the "Mac" with a base commit.
        self.main = root / "main"
        self.main.mkdir()
        sh("git", "init", "-q", "-b", "main", cwd=self.main)
        self._ident(self.main, sign=False)
        (self.main / "a.txt").write_text("base\n")
        sh("git", "add", "a.txt", cwd=self.main)
        sh("git", "commit", "-q", "-m", "base", cwd=self.main)
        # Lead clone in the "VM".
        self.lead = root / "lead"
        sh("git", "clone", "-q", str(self.main), str(self.lead))
        self._ident(self.lead, sign=sign_commits)
        sh("git", "checkout", "-q", "-b", "feat", cwd=self.lead)
        self.share = root / "share"
        self.share.mkdir()
        self.outbox = self.share / ".lead-outbox"
        self.export_state = root / "export-state"
        self.import_state = root / "import-state"

    def _ident(self, repo: Path, sign: bool):
        sh("git", "config", "user.name", "lead", cwd=repo)
        sh("git", "config", "user.email", "lead@agent-sandbox", cwd=repo)
        if sign:
            sh("git", "config", "gpg.format", "ssh", cwd=repo)
            sh("git", "config", "user.signingkey", str(self.key), cwd=repo)
            sh("git", "config", "commit.gpgsign", "true", cwd=repo)

    def commit(self, text: str, sign: bool | None = None):
        (self.lead / "a.txt").write_text(text)
        sh("git", "add", "a.txt", cwd=self.lead)
        args = ["git", "commit", "-q", "-m", text.strip()]
        if sign is False:
            args.insert(2, "--no-gpg-sign")
        sh(*args, cwd=self.lead)
        return sh("git", "rev-parse", "HEAD", cwd=self.lead).strip()

    def export(self, repo="dotfiles", bookmarks=("feat",), key=None, repo_dir=None):
        return lead_export.export(repo, repo_dir or self.lead, list(bookmarks), outbox=self.outbox,
                                  key=key or self.key, state_dir=self.export_state,
                                  repos_root=self.root, ssh_keygen="ssh-keygen")

    def do_import(self, name, dry_run=False, repos=None):
        return lead_import.import_bundle(
            name, repos=repos or {"dotfiles": self.main, "skills": self.main},
            source=lead_import.DirSource(self.share, ".lead-outbox"), allowed=self.allowed,
            state_dir=self.import_state, dry_run=dry_run)

    def remote_ref(self, b="feat"):
        r = subprocess.run(["git", "rev-parse", "--verify", "-q", f"refs/remotes/lead/{b}"],
                           cwd=self.main, capture_output=True, text=True, env=GIT_ENV)
        return r.stdout.strip() or None

    def incoming_refs(self):
        return sh("git", "for-each-ref", "refs/lead-incoming/", cwd=self.main).strip()

    def log_lines(self):
        p = self.import_state / "import.log"
        return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


class LeadTransferTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.f = Fixture(Path(self.td.name))

    def tearDown(self):
        self.td.cleanup()

    def test_happy_path(self):
        sha = self.f.commit("one\n")
        m = self.f.export()
        self.assertEqual(m["seq"], 1)
        for suffix in (".bundle", ".manifest.json", ".manifest.json.sig"):
            self.assertTrue((self.f.outbox / f"dotfiles-1{suffix}").is_file())
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(self.f.remote_ref(), sha)
        self.assertEqual(rec["new_commits"], 1)
        self.assertTrue(rec["key"].startswith("SHA256:"))
        self.assertEqual(self.f.incoming_refs(), "")
        self.assertEqual(self.f.log_lines()[-1]["result"], "accepted")
        st = json.loads((self.f.import_state / "state.json").read_text())
        self.assertEqual(st["dotfiles"], 1)

    def test_replay_refused(self):
        self.f.commit("one\n")
        self.f.export()
        self.assertEqual(self.f.do_import("dotfiles-1")["result"], "accepted")
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("not newer", rec["reason"])

    def test_tampered_bundle_refused(self):
        self.f.commit("one\n")
        self.f.export()
        b = self.f.outbox / "dotfiles-1.bundle"
        data = bytearray(b.read_bytes())
        data[-1] ^= 0xFF
        b.write_bytes(bytes(data))
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("sha256", rec["reason"])
        self.assertIsNone(self.f.remote_ref())

    def test_swapped_bundle_same_refs_refused(self):
        # Agent replaces the bundle with one holding other objects.
        self.f.commit("one\n")
        self.f.export()
        other = self.f.root / "other.bundle"
        sh("git", "bundle", "create", str(other), "main", cwd=self.f.main)
        shutil.copy(other, self.f.outbox / "dotfiles-1.bundle")
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")

    def test_tampered_manifest_refused(self):
        self.f.commit("one\n")
        self.f.export()
        mp = self.f.outbox / "dotfiles-1.manifest.json"
        m = json.loads(mp.read_text())
        m["refs"]["refs/heads/feat"] = "0" * 40
        mp.write_text(json.dumps(m))
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("signature", rec["reason"])

    def test_wrong_key_refused(self):
        self.f.commit("one\n")
        other = self.f.root / "keys/agent"
        keygen(other)
        self.f.export(key=other)
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("signature", rec["reason"])

    def test_unsigned_commit_refused(self):
        self.f.commit("one\n")
        self.f.commit("two\n", sign=False)
        self.f.export()
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("without a good lead signature", rec["reason"])
        self.assertIsNone(self.f.remote_ref())
        self.assertEqual(self.f.incoming_refs(), "")

    def test_name_mismatch_refused(self):
        # A valid signed manifest for dotfiles-1, renamed to skills-1.
        self.f.commit("one\n")
        self.f.export()
        for suffix in (".bundle", ".manifest.json", ".manifest.json.sig"):
            os.rename(self.f.outbox / f"dotfiles-1{suffix}", self.f.outbox / f"skills-1{suffix}")
        rec = self.f.do_import("skills-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("manifest names", rec["reason"])

    def test_unknown_repo_and_bad_name_refused(self):
        self.assertIn("unknown repo", self.f.do_import("evil-1")["reason"])
        self.assertIn("REPO-SEQ", self.f.do_import("../x-1")["reason"])
        self.assertIn("REPO-SEQ", self.f.do_import("dotfiles-0")["reason"])

    def test_symlinked_outbox_refused(self):
        self.f.commit("one\n")
        self.f.export()
        real = self.f.share / "real-outbox"
        os.rename(self.f.outbox, real)
        os.symlink(real, self.f.outbox)
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("outbox", rec["reason"])

    def test_symlinked_file_refused(self):
        self.f.commit("one\n")
        self.f.export()
        b = self.f.outbox / "dotfiles-1.bundle"
        real = self.f.root / "real.bundle"
        os.rename(b, real)
        os.symlink(real, b)
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("cannot open", rec["reason"])

    def test_fifo_refused(self):
        self.f.commit("one\n")
        self.f.export()
        b = self.f.outbox / "dotfiles-1.bundle"
        b.unlink()
        os.mkfifo(b)
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused")
        self.assertIn("not a regular file", rec["reason"])

    def test_dry_run_moves_nothing(self):
        self.f.commit("one\n")
        self.f.export()
        rec = self.f.do_import("dotfiles-1", dry_run=True)
        self.assertEqual(rec["result"], "dry-run ok", rec)
        self.assertIsNone(self.f.remote_ref())
        self.assertFalse((self.f.import_state / "state.json").exists())
        self.assertEqual(self.f.do_import("dotfiles-1")["result"], "accepted")

    def test_export_refuses_existing_target(self):
        self.f.commit("one\n")
        self.f.outbox.mkdir()
        os.symlink(self.f.root / "victim", self.f.outbox / "dotfiles-1.bundle")
        with self.assertRaises(FileExistsError):
            self.f.export()
        self.assertFalse((self.f.root / "victim").exists())

    def test_export_refuses_symlinked_outbox(self):
        self.f.commit("one\n")
        target = self.f.root / "elsewhere"
        target.mkdir()
        os.symlink(target, self.f.outbox)
        with self.assertRaises(OSError):
            self.f.export()
        self.assertEqual(list(target.iterdir()), [])

    def test_export_bad_bookmark(self):
        with self.assertRaises(lead_export.ExportError):
            self.f.export(bookmarks=("../x",))

    def test_export_refuses_repo_outside_root(self):
        self.f.commit("one\n")
        outside = Path(tempfile.mkdtemp())
        try:
            with self.assertRaises(lead_export.ExportError):
                lead_export.export("dotfiles", self.f.lead, ["feat"], outbox=self.f.outbox,
                                   key=self.f.key, state_dir=self.f.export_state,
                                   repos_root=outside, ssh_keygen="ssh-keygen")
        finally:
            shutil.rmtree(outside)

    def test_sensitive_paths_reported(self):
        (self.f.lead / "dot_config").mkdir()
        (self.f.lead / "dot_config/x.lua").write_text("x\n")
        sh("git", "add", "dot_config/x.lua", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "lua", cwd=self.f.lead)
        self.f.export()
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(rec["sensitive"], ["dot_config/x.lua"])

    def test_sensitive_nonascii_and_nested_skill(self):
        d = self.f.lead / "dot_config"
        d.mkdir()
        (d / "\u00e9.lua").write_text("x\n")
        s = self.f.lead / ".agents/skills/rex-team/scripts"
        s.mkdir(parents=True)
        (s / "x.py").write_text("x\n")
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "q", cwd=self.f.lead)
        self.f.export()
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(sorted(rec["sensitive"]),
                         [".agents/skills/rex-team/scripts/x.py", "dot_config/\u00e9.lua"])

    def test_sensitive_editor_folders(self):
        # Review C7 m9: editor project settings can run code.
        for rel in (".zed/settings.json", "a/.idea/workspace.xml", ".helix/config.toml", "zed/x.txt"):
            p = self.f.lead / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x\n")
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "editors", cwd=self.f.lead)
        self.f.export()
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(sorted(rec["sensitive"]),
                         [".helix/config.toml", ".zed/settings.json", "a/.idea/workspace.xml"])

    def test_sensitive_case_and_new_names(self):
        # Review C8 M3: APFS ignores case, so .Claude/ loads as .claude/ on
        # the Mac; other files that run code or steer an agent.
        rels = (".Claude/settings.json", "a/CLAUDE.MD", ".VSCode/tasks.json", "Makefile",
                ".envrc.x/y", ".exrc", ".devcontainer/devcontainer.json", "a/.husky/pre-commit",
                "package.json", ".cargo/config.toml", "src/ok.py")
        for rel in rels:
            p = self.f.lead / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x\n")
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "case", cwd=self.f.lead)
        self.f.export()
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(sorted(rec["sensitive"]),
                         sorted([".Claude/settings.json", "a/CLAUDE.MD", ".VSCode/tasks.json",
                                 "Makefile", ".exrc", ".devcontainer/devcontainer.json",
                                 "a/.husky/pre-commit", "package.json", ".cargo/config.toml"]))

    def test_is_sensitive_unicode(self):
        for rel in (".claude/\u017fettings.json", ".mi\u017fe/config.toml", "sub/JUSTFILE",
                    "x/.ENV.local", "GEMINI.md"):
            self.assertTrue(lead_import.is_sensitive(rel), rel)
        for rel in ("docs/readme.md", "envrc.md", "a/claude.mdx", "binary/x", "zed/x.txt"):
            self.assertFalse(lead_import.is_sensitive(rel), rel)

    def _commit_all(self, add=True):
        if add:
            sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "x", cwd=self.f.lead)
        seq = self.f.export()["seq"]
        rec = self.f.do_import(f"dotfiles-{seq}")
        self.assertEqual(rec["result"], "accepted", rec)
        return rec["sensitive"]

    def test_symlink_named_claude(self):
        os.symlink("../elsewhere", self.f.lead / ".claude")
        self.assertEqual(self._commit_all(), [".claude -> ../elsewhere"])

    def test_symlink_neutral_name(self):
        os.symlink(".claude", self.f.lead / "docs")
        self.assertEqual(self._commit_all(), ["docs -> .claude"])

    def _write_paths(self, *paths):
        for rel in paths:
            path = self.f.lead / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n")

    def test_unchanged_symlink_target_reported_on_next_import(self):
        os.symlink("docs/cfg", self.f.lead / ".claude")
        self.assertEqual(self._commit_all(), [".claude -> docs/cfg"])
        self._write_paths("docs/cfg/settings.json", "docs/cfg-old/settings.json")
        self.assertEqual(self._commit_all(),
                         ["docs/cfg/settings.json (below link .claude -> docs/cfg)"])

    def test_symlink_in_other_incoming_tip_is_scanned(self):
        os.symlink("docs/cfg", self.f.lead / ".claude")
        self._commit_all()
        sh("git", "checkout", "-q", "-b", "other", "HEAD^", cwd=self.f.lead)
        self._write_paths("docs/cfg")  # A change to the target itself also counts.
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "target", cwd=self.f.lead)
        self.f.export(bookmarks=("feat", "other"))
        rec = self.f.do_import("dotfiles-2")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(rec["sensitive"], ["docs/cfg (below link .claude -> docs/cfg)"])

    def test_symlink_target_hit_escapes_each_name(self):
        os.symlink("docs/cfg\t", self.f.lead / "alias\n")
        self._commit_all()
        self._write_paths("docs/cfg\t/settings.json\n")
        self.assertEqual(self._commit_all(), [
            r"docs/cfg\t/settings.json\n (below link alias\n -> docs/cfg\t)",
        ])

    def test_replacing_symlink_with_sensitive_folder(self):
        link = self.f.lead / ".claude"
        os.symlink("docs/cfg", link)
        self.assertEqual(self._commit_all(), [".claude -> docs/cfg"])
        link.unlink()
        self._write_paths(".claude/settings.json")
        # The last lead ref still has the link, so the new file is labelled too.
        self.assertEqual(self._commit_all(), [
            ".claude", ".claude/settings.json (below link .claude -> docs/cfg)",
        ])

    def test_paths_below_tip_links_with_outside_targets(self):
        # A tip cannot contain both a link and its descendant, so commit the
        # files first, then replace their folders with links before importing.
        self._write_paths("abs/old.txt", "sub/rel/old.txt", "elsewhere/ok.txt")
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "folders", cwd=self.f.lead)
        for rel, target in (("abs", "/elsewhere"), ("sub/rel", "../../elsewhere")):
            link = self.f.lead / rel
            shutil.rmtree(link)
            os.symlink(target, link)
        self.assertEqual(self._commit_all(), [
            "abs -> /elsewhere",
            "abs/old.txt (below link abs -> /elsewhere)",
            "sub/rel -> ../../elsewhere",
            "sub/rel/old.txt (below link sub/rel -> ../../elsewhere)",
        ])

    def test_chained_symlink_with_target_suffix(self):
        (self.f.lead / "nested").mkdir()
        os.symlink("../jump/sub", self.f.lead / "nested/.claude")
        os.symlink("docs/./cfg", self.f.lead / "jump")
        self._commit_all()
        self._write_paths("docs/cfg/sub/settings.json")
        self.assertEqual(self._commit_all(), [
            "docs/cfg/sub/settings.json (below link nested/.claude -> ../jump/sub)",
        ])

    def test_chain_over_eight_steps_is_a_hit(self):
        for step in range(9):
            os.symlink(f"link{step + 1}", self.f.lead / f"link{step}")
        self._commit_all()
        self.f.commit("unrelated\n")
        self.f.export()
        rec = self.f.do_import("dotfiles-2")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(rec["sensitive"], ["link0 -> link1 (link chain exceeds 8 steps or a size limit)"])

    def test_link_target_in_other_letter_case(self):
        os.symlink("CFG", self.f.lead / ".claude")
        self._commit_all()
        self._write_paths("cfg/settings.json")
        self.assertEqual(self._commit_all(), ["cfg/settings.json (below link .claude -> CFG)"])

    def test_dot_dot_after_a_link(self):
        (self.f.lead / "sub").mkdir()
        os.symlink("deep/x/y", self.f.lead / "sub/l")
        os.symlink("sub/l/../cfg", self.f.lead / ".claude")
        self._commit_all()
        self._write_paths("sub/deep/x/cfg/settings.json")
        self.assertEqual(self._commit_all(), [
            "sub/deep/x/cfg/settings.json (below link .claude -> sub/l/../cfg)",
        ])

    def test_link_only_in_local_ref(self):
        os.symlink("cfg", self.f.main / ".claude")
        sh("git", "add", ".claude", cwd=self.f.main)
        sh("git", "commit", "-q", "-m", "link", cwd=self.f.main)
        self._write_paths("cfg/settings.json")
        self.assertEqual(self._commit_all(), ["cfg/settings.json (below link .claude -> cfg)"])

    def test_cross_tree_link_chain(self):
        # "a" is a link in one tree (main: a -> d) and a folder in another
        # (lead: a/b -> c, L -> a/b). The merged link trie must still label
        # a file below the target that the folder route reaches.
        os.symlink("d", self.f.main / "a")
        sh("git", "add", "a", cwd=self.f.main)
        sh("git", "commit", "-q", "-m", "link a", cwd=self.f.main)
        (self.f.lead / "a").mkdir()
        os.symlink("c", self.f.lead / "a/b")
        os.symlink("a/b", self.f.lead / "L")
        self.assertEqual(self._commit_all(), ["L -> a/b", "a/b -> c"])
        self._write_paths("a/c/settings.json")
        self.assertEqual(self._commit_all(), ["a/c/settings.json (below link a/b -> c)"])

    def test_link_only_in_lead_ref(self):
        os.symlink("cfg", self.f.lead / ".claude")
        self._commit_all()
        sh("git", "checkout", "-q", "-b", "other", "HEAD^", cwd=self.f.lead)
        self._write_paths("cfg/settings.json")
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "target", cwd=self.f.lead)
        self.f.export(bookmarks=("other",))
        rec = self.f.do_import("dotfiles-2")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(rec["sensitive"], ["cfg/settings.json (below link .claude -> cfg)"])

    def test_same_link_in_many_refs_counts_once(self):
        os.symlink("a.txt", self.f.main / "lnk")
        sh("git", "add", "lnk", cwd=self.f.main)
        sh("git", "commit", "-q", "-m", "link", cwd=self.f.main)
        sh("git", "branch", "copy", cwd=self.f.main)
        (self.f.main / "b.txt").write_text("x\n")
        sh("git", "add", "b.txt", cwd=self.f.main)
        sh("git", "commit", "-q", "-m", "more", cwd=self.f.main)
        self.f.commit("one\n")
        self.f.export()
        with unittest.mock.patch.object(lead_import, "MAX_OTHER_LINKS", 1):
            rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(rec["sensitive"], ["a.txt (below link lnk -> a.txt)"])

    def _main_link(self, rel, target):
        os.symlink(target, self.f.main / rel)
        sh("git", "add", rel, cwd=self.f.main)
        sh("git", "commit", "-q", "-m", "link", cwd=self.f.main)

    def test_link_target_in_other_unicode_form(self):
        os.symlink("caf\u00e9", self.f.lead / ".claude")
        self._commit_all()
        self._write_paths("cafe\u0301/settings.json")
        hits = self._commit_all()
        self.assertEqual(len(hits), 1, hits)
        self.assertIn("(below link .claude -> ", hits[0])

    def test_link_out_of_the_repo_and_back(self):
        absolute = f"{os.path.realpath(self.f.main)}/cfg2"
        for rel, target in ((".claude", "../MAIN/cfg1"), (".agents", absolute)):
            os.symlink(target, self.f.lead / rel)
        self._commit_all()
        self._write_paths("cfg1/settings.json", "cfg2/x.md")
        self.assertEqual(self._commit_all(), [
            "cfg1/settings.json (below link .claude -> ../MAIN/cfg1)",
            f"cfg2/x.md (below link .agents -> {absolute})",
        ])

    def test_link_only_in_detached_head(self):
        sh("git", "checkout", "-q", "--detach", cwd=self.f.main)
        self._main_link(".claude", "cfg")
        os.unlink(self.f.main / ".claude")  # only HEAD has it
        self._write_paths("cfg/settings.json")
        self.assertEqual(self._commit_all(), ["cfg/settings.json (below link .claude -> cfg)"])

    def test_link_only_on_disk(self):
        os.symlink("cfg", self.f.main / ".claude")
        self._write_paths("cfg/settings.json")
        self.assertEqual(self._commit_all(), ["cfg/settings.json (below link .claude -> cfg)"])

    def test_same_path_with_other_targets_in_other_refs(self):
        self._main_link(".claude", "one")
        sh("git", "branch", "old", cwd=self.f.main)
        os.unlink(self.f.main / ".claude")
        self._main_link(".claude", "two")
        self._write_paths("one/x", "two/x")
        self.assertEqual(self._commit_all(), [
            "one/x (below link .claude -> one)", "two/x (below link .claude -> two)",
        ])

    def test_other_refs_over_a_limit_do_not_refuse(self):
        for i in range(4):
            (self.f.main / f"f{i}").write_text("x\n")
        sh("git", "add", "-A", cwd=self.f.main)
        sh("git", "commit", "-q", "-m", "many", cwd=self.f.main)
        self.f.commit("one\n")
        self.f.export()
        with unittest.mock.patch.object(lead_import, "MAX_TREE_ENTRIES", 3):
            rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual(rec["sensitive"], ["link scan incomplete: HEAD exceeds a limit"])

    def test_long_links_and_case_fan_out_are_bounded(self):
        import time
        blob = self.f.root / "blob"

        def add(path, text):
            blob.write_text(text)
            oid = sh("git", "hash-object", "-w", str(blob), cwd=self.f.lead).strip()
            sh("git", "update-index", "--add", "--cacheinfo", f"120000,{oid},{path}", cwd=self.f.lead)

        for level in range(6):
            for name in (f"L{level}", f"l{level}"):
                add(name, f"l{level + 1}/" + "d/" * 120 + name)
        for top in range(100):
            add(f"top{top}", "l0/" + "d/" * 120)
        add("long", "a/" * 2000)
        sh("git", "commit", "-q", "-m", "links", cwd=self.f.lead)
        self.f.export()
        start = time.monotonic()
        rec = self.f.do_import("dotfiles-1")
        self.assertLess(time.monotonic() - start, 60)
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertIn(f"long -> {'a/' * 2000} (link chain exceeds 8 steps or a size limit)",
                      rec["sensitive"])

    def test_gpas_spec_import(self):
        self.assertEqual(lead_import.REPOS["gpas-spec"],
                         lead_import.HOME / "Projects/personal/corntoole/gpas-spec")
        self.f.commit("one\n")
        self.f.export(repo="gpas-spec")
        rec = self.f.do_import("gpas-spec-1", repos={"gpas-spec": self.f.main})
        self.assertEqual(rec["result"], "accepted", rec)
        self.assertEqual((rec["repo"], rec["seq"]), ("gpas-spec", 1))

    def test_tip_tree_and_symlink_limits_refuse(self):
        os.symlink("a.txt", self.f.lead / "link1")
        os.symlink("a.txt", self.f.lead / "link2")
        sh("git", "add", "-A", cwd=self.f.lead)
        sh("git", "commit", "-q", "-m", "links", cwd=self.f.lead)
        self.f.export()
        for name, limit, message in (("MAX_TREE_ENTRIES", 2, "2 tree entries per tip"),
                                     ("MAX_TIP_LINKS", 1, "1 symlinks"),
                                     ("MAX_LINK_BYTES", 4, "4 bytes")):
            with self.subTest(limit=name), unittest.mock.patch.object(lead_import, name, limit):
                rec = self.f.do_import("dotfiles-1")
                self.assertEqual(rec["result"], "refused", rec)
                self.assertIn(message, rec["reason"])
                self.assertIsNone(self.f.remote_ref())
                self.assertEqual(self.f.incoming_refs(), "")
        self.assertEqual(self.f.do_import("dotfiles-1")["result"], "accepted")

    def test_sensitive_build_config_names(self):
        names = ("TOX.INI", "Noxfile.py", "setup.cfg", "vite.config.ts", "Vitest.Config.mts",
                 "jest.config.cjs", "Webpack.config.js", "playwright.config.ts", "Rakefile",
                 "Gemfile", ".PYTHON-VERSION", ".nvmrc")
        paths = [f"project/{name}" for name in names]
        self._write_paths(*paths, "project/vitest.config", "project/Gemfile.lock")
        self.assertEqual(self._commit_all(), sorted(paths))

    def test_symlink_target_control_chars_one_line(self):
        os.symlink("a\x1b]52;c;x\x07\nb\rc\td", self.f.lead / "lnk")
        hits = self._commit_all()
        self.assertEqual(len(hits), 1)
        self.assertFalse(any(c in hits[0] for c in "\x1b\x07\n\r\t"), hits)
        self.assertEqual(hits[0], "lnk -> a\\x1b]52;c;x\\x07\\nb\\x0dc\\td")
        # The printed line is also free of raw control characters.
        line = f"  SENSITIVE {lead_import.clean(hits[0])}"
        self.assertEqual(len(line.splitlines()), 1)

    def test_gitlink(self):
        sub = self.f.root / "sub"
        sub.mkdir()
        sh("git", "init", "-q", "-b", "main", cwd=sub)
        sh("git", "-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q",
           "--allow-empty", "-m", "s", cwd=sub)
        sha = sh("git", "rev-parse", "HEAD", cwd=sub).strip()
        sh("git", "update-index", "--add", "--cacheinfo", f"160000,{sha},vendor/thing", cwd=self.f.lead)
        self.assertEqual(self._commit_all(add=False), ["vendor/thing -> gitlink"])

    def test_bare_component_matches(self):
        for rel in (".Claude", "a/.Claude", "a/.claudex"):
            self.assertEqual(lead_import.is_sensitive(rel), not rel.endswith("x"), rel)
        os.makedirs(self.f.lead / "a")
        (self.f.lead / "a/.Claude").write_text("x\n")
        self.assertEqual(self._commit_all(), ["a/.Claude"])

    def test_sensitive_equals_vendored(self):
        vm = (Path(__file__).resolve().parents[1]
              / "lead-skills/rex-team/scripts/vm_workspace.py")
        spec = importlib.util.spec_from_file_location("vm_workspace_vendored", vm)
        mod = importlib.util.module_from_spec(spec)
        # The vendored file imports "sandbox"; a stub keeps sys.path unchanged.
        with unittest.mock.patch.dict(sys.modules, {"sandbox": types.ModuleType("sandbox")}):
            spec.loader.exec_module(mod)
        self.assertEqual(set(lead_import.SENSITIVE), set(mod.SENSITIVE))

    def test_pinned_key_mismatch_refused(self):
        self.f.commit("one\n")
        self.f.export()
        rec = lead_import.import_bundle(
            "dotfiles-1", repos={"dotfiles": self.f.main},
            source=lead_import.DirSource(self.f.share, ".lead-outbox"), allowed=self.f.allowed,
            state_dir=self.f.import_state, pinned_key="SHA256:" + "A" * 43)
        self.assertEqual(rec["result"], "refused", rec)
        self.assertIn("pinned", rec["reason"])
        self.assertIsNone(self.f.remote_ref())

    def test_ref_update_is_all_or_nothing(self):
        self.f.commit("one\n")
        sh("git", "branch", "aaa", cwd=self.f.lead)
        # refs/remotes/lead/feat/x blocks creating refs/remotes/lead/feat.
        base = sh("git", "rev-parse", "main", cwd=self.f.main).strip()
        sh("git", "update-ref", "refs/remotes/lead/feat/x", base, cwd=self.f.main)
        self.f.export(bookmarks=("aaa", "feat"))
        rec = self.f.do_import("dotfiles-1")
        self.assertEqual(rec["result"], "refused", rec)
        self.assertIn("no ref moved", rec["reason"])
        self.assertIsNone(self.f.remote_ref("aaa"))
        self.assertEqual(self.f.incoming_refs(), "")
        self.assertFalse((self.f.import_state / "state.json").exists())

    def test_sequence_increments(self):
        self.f.commit("one\n")
        self.assertEqual(self.f.export()["seq"], 1)
        self.f.commit("two\n")
        self.assertEqual(self.f.export()["seq"], 2)
        self.assertEqual(self.f.do_import("dotfiles-2")["result"], "accepted")
        self.assertEqual(self.f.do_import("dotfiles-1")["result"], "refused")


class SeedCloneTest(unittest.TestCase):
    def setUp(self):
        import lead_clone
        import lead_seed
        self.lead_clone, self.lead_seed = lead_clone, lead_seed
        self.td = tempfile.TemporaryDirectory()
        self.f = Fixture(Path(self.td.name))
        sh("git", "branch", "feat-x", cwd=self.f.main)
        sh("git", "branch", "private", cwd=self.f.main)
        lead_seed.REPOS = {"dotfiles": self.f.main}
        lead_seed.STATE_DIR = self.f.import_state
        self.n = 0

    def tearDown(self):
        self.td.cleanup()

    def seed(self, *branches, fetch=False):
        import contextlib
        import io
        self.n += 1
        out = self.f.root / f"seed{self.n}.bundle"
        buf = io.StringIO()
        args = ["--out", str(out)] + (["--fetch"] if fetch else []) + ["dotfiles", *branches]
        with contextlib.redirect_stdout(buf):
            self.assertEqual(self.lead_seed.main(args), 0)
        return out, json.loads(buf.getvalue().splitlines()[0])["sha256"]

    def clone(self, bundle, sha, *extra):
        return self.lead_clone.main(["--bundle", str(bundle), *extra, "dotfiles", sha,
                                     "--into", str(self.f.root / "repos/dotfiles")])

    def test_seed_named_branches_only(self):
        b, sha = self.seed("main", "feat-x")
        self.assertEqual(self.clone(b, sha), 0)
        into = self.f.root / "repos/dotfiles"
        branches = sh("git", "branch", "--format=%(refname:short)", cwd=into).split()
        self.assertEqual(sorted(branches), ["feat-x", "main"])  # not "private"
        self.assertTrue((into / ".jj").is_dir())
        self.assertEqual(self.f.log_lines()[-1]["event"], "seed")

    def test_seed_and_clone_gpas_spec(self):
        import contextlib
        import io
        self.lead_seed.REPOS = {"gpas-spec": self.f.main}
        out = self.f.root / "gpas.bundle"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(self.lead_seed.main(["--out", str(out), "gpas-spec", "main"]), 0)
        sha = json.loads(buf.getvalue().splitlines()[0])["sha256"]
        into = self.f.root / "repos/gpas-spec"
        self.assertEqual(self.lead_clone.main(
            ["--bundle", str(out), "gpas-spec", sha, "--into", str(into)]), 0)
        self.assertTrue((into / ".jj").is_dir())

    def test_seed_unknown_branch(self):
        with self.assertRaises(SystemExit):
            self.seed("nope")

    def test_clone_refuses_wrong_sha(self):
        b, sha = self.seed("main")
        b.write_bytes(b.read_bytes() + b"x")
        self.assertEqual(self.clone(b, sha), 1)
        self.assertFalse((self.f.root / "repos/dotfiles").exists())

    def test_clone_stdin_and_fetch(self):
        import io
        b, sha = self.seed("main")
        into = self.f.root / "repos/dotfiles"
        rc = self.lead_clone.main(["--stdin", "dotfiles", sha, "--into", str(into)],
                                  stdin=io.BytesIO(b.read_bytes()))
        self.assertEqual(rc, 0)
        self.assertEqual(self.clone(b, sha), 1)  # exists: refused without --fetch
        b2, sha2 = self.seed("feat-x", fetch=True)
        self.assertEqual(self.clone(b2, sha2, "--fetch"), 0)
        refs = sh("git", "for-each-ref", "--format=%(refname)", "refs/remotes/mac/", cwd=into).split()
        self.assertEqual(refs, ["refs/remotes/mac/feat-x"])


class ClientArgsTest(unittest.TestCase):
    def test_is_sign(self):
        import lead_ssh_keygen as c
        self.assertTrue(c.is_sign(["-q", "-Y", "sign", "-n", "git"]))
        self.assertTrue(c.is_sign(["-Y", "sign", "-f", "k", "-n", "git"]))
        self.assertFalse(c.is_sign(["-Y", "verify", "-n", "git"]))
        self.assertFalse(c.is_sign(["-Y"]))


class CleanTest(unittest.TestCase):
    def test_escapes_removed(self):
        out = lead_import.clean("ok\x1b]52;c;QUJD\x07 \x9b2J\tx\n")
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)
        self.assertNotIn("\x9b", out)
        self.assertIn("\tx\n", out)


class SignerTest(unittest.TestCase):
    def setUp(self):
        import lead_signer
        import lead_ssh_keygen
        self.signer, self.client = lead_signer, lead_ssh_keygen
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)
        self.key = self.root / "key"
        pub = keygen(self.key)
        self.allowed = self.root / "allowed"
        self.allowed.write_text(f'lead@agent-sandbox namespaces="git,lead-bundle" {pub}\n')
        self.sock = str(self.root / "s.sock")

    def tearDown(self):
        self.td.cleanup()

    def serve_once(self, uid):
        import socket
        import threading
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(self.sock)
        srv.listen(1)

        def run():
            conn, _ = srv.accept()
            with conn:
                conn.settimeout(10)
                reply, self.rec = self.signer.handle(conn, uid, 1, key=str(self.key))
                self.signer.finish(conn, reply)
            srv.close()
        t = threading.Thread(target=run)
        t.start()
        return t

    def verify(self, data: bytes, sig: bytes, ns: str) -> bool:
        sp = self.root / "x.sig"
        sp.write_bytes(sig)
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(self.allowed), "-I",
                            "lead@agent-sandbox", "-n", ns, "-s", str(sp)], input=data, capture_output=True)
        return r.returncode == 0

    def test_sign_and_verify(self):
        t = self.serve_once(1001)
        sig = self.client.sign("lead-bundle", b"manifest\n", self.sock)
        t.join()
        self.assertTrue(self.verify(b"manifest\n", sig, "lead-bundle"))
        self.assertEqual(self.rec["result"], "signed")
        self.assertEqual(len(self.rec["sha256"]), 64)

    def test_git_commit_logged(self):
        t = self.serve_once(1001)
        self.client.sign("git", b"tree abc\nauthor x\n\nsubject line\nbody\n", self.sock)
        t.join()
        self.assertEqual(self.rec["tree"], "abc")
        self.assertEqual(self.rec["subject"], "subject line")

    def test_wrong_uid_refused(self):
        t = self.serve_once(501)
        with self.assertRaises(RuntimeError):
            self.client.sign("git", b"x", self.sock)
        t.join()
        self.assertIn("not allowed", self.rec["reason"])

    def test_other_namespace_refused(self):
        t = self.serve_once(1001)
        with self.assertRaises(RuntimeError):
            self.client.sign("file", b"x", self.sock)
        t.join()
        self.assertEqual(self.rec["result"], "refused")

    def test_client_writes_sig_file(self):
        f = self.root / "m.json"
        f.write_bytes(b"{}\n")
        t = self.serve_once(1001)
        old = self.client.SOCK
        self.client.SOCK = self.sock
        try:
            import importlib  # noqa: F401
            # lead-export puts -q first.
            rc = self.client.main(["-q", "-Y", "sign", "-f", "/x.pub", "-n", "lead-bundle", str(f)])
        finally:
            self.client.SOCK = old
        t.join()
        self.assertEqual(rc, 0)
        self.assertTrue(self.verify(b"{}\n", (self.root / "m.json.sig").read_bytes(), "lead-bundle"))


    def test_manifest_summary(self):
        m = json.dumps({"repo": "dotfiles", "seq": 3, "refs": {"refs/heads/x": "a" * 40}}).encode()
        self.assertEqual(self.signer.manifest_summary(m),
                         {"repo": "dotfiles", "seq": "3", "refs": {"refs/heads/x": "a" * 40}})
        self.assertEqual(self.signer.manifest_summary(b"[1]"), {"manifest": "not an object"})


if __name__ == "__main__":
    unittest.main()
