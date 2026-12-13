"""Tests for lead_export and lead_import (run in the VM: python3 -m unittest)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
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

    def export(self, repo="dotfiles", bookmarks=("feat",), key=None):
        return lead_export.export(repo, self.lead, list(bookmarks), outbox=self.outbox,
                                  key=key or self.key, state_dir=self.export_state)

    def do_import(self, name, dry_run=False, repos=None):
        return lead_import.import_bundle(
            name, repos=repos or {"dotfiles": self.main, "skills": self.main},
            share_root=self.share, outbox_rel=".lead-outbox", allowed=self.allowed,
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
        lead_seed.REPOS = {"dotfiles": self.f.main}
        lead_seed.SHARE_ROOT = self.f.share
        lead_seed.STATE_DIR = self.f.import_state

    def tearDown(self):
        self.td.cleanup()

    def seed(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(self.lead_seed.main(["dotfiles"]), 0)
        return json.loads(buf.getvalue().splitlines()[0])

    def test_seed_then_clone(self):
        s = self.seed()
        into = self.f.root / "repos/dotfiles"
        rc = self.lead_clone.main([s["name"], s["sha256"], "--inbox", str(self.f.share / ".lead-inbox"),
                                   "--into", str(into)])
        self.assertEqual(rc, 0)
        branches = sh("git", "branch", "--format=%(refname:short)", cwd=into).split()
        self.assertEqual(sorted(branches), ["feat-x", "main"])
        self.assertTrue((into / ".jj").is_dir())
        self.assertEqual(self.f.log_lines()[-1]["event"], "seed")

    def test_clone_refuses_wrong_sha(self):
        s = self.seed()
        p = self.f.share / ".lead-inbox" / f"{s['name']}.bundle"
        p.write_bytes(p.read_bytes() + b"x")
        into = self.f.root / "repos/dotfiles"
        rc = self.lead_clone.main([s["name"], s["sha256"], "--inbox", str(self.f.share / ".lead-inbox"),
                                   "--into", str(into)])
        self.assertEqual(rc, 1)
        self.assertFalse(into.exists())


if __name__ == "__main__":
    unittest.main()
