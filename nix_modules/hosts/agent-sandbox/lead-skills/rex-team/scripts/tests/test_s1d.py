import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SCRIPTS))

import rex_readiness
import rexio
import sandbox
import vm_workspace


def snapshot(top):
    found = {}
    for base, dirs, names in os.walk(top):
        for name in names + dirs:
            path = os.path.join(base, name)
            if os.path.isfile(path) and not os.path.islink(path):
                found[os.path.relpath(path, top)] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            else:
                found[os.path.relpath(path, top)] = "dir/link"
    return found


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tmp_path = Path(self.tmp.name).resolve()
        self.root = self.tmp_path / "vm"
        self.root.mkdir()
        patcher = mock.patch.dict(os.environ, {
            "REX_TEAM_AGENT_WORK": str(self.root),
            "REX_TEAM_STATE_DIR": str(self.tmp_path / "state"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("REX_TEAM_SANDBOX", "REX_TEAM_SANDBOX_REASON", "REX_TEAM_RUNS_DIR"):
            os.environ.pop(name, None)
        self.lead = self.tmp_path / "lead"
        (self.lead / "pkg").mkdir(parents=True)
        (self.lead / ".git").mkdir()
        (self.lead / "a.txt").write_text("one\n")
        (self.lead / "pkg" / "b.py").write_text("print(1)\n")
        (self.lead / "untracked.env").write_text("SECRET=1\n")
        self.tracked = ["a.txt", "pkg/b.py"]
        p = mock.patch.object(vm_workspace, "list_tracked", lambda src: list(self.tracked))
        p.start()
        self.addCleanup(p.stop)
        self.out = self.tmp_path / "out" / "x.patch"

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = vm_workspace.main(list(argv))
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    def export(self):
        code, out, err = self.cli("export", "--src", str(self.lead), "--name", "w1")
        self.assertEqual(code, 0, err)
        self.copy = self.root / "w1"
        return json.loads(out)

    def collect(self):
        code, out, err = self.cli("collect", "--src", str(self.lead), "--name", "w1",
                                  "--out", str(self.out))
        return code, (json.loads(out) if out else None), err

    def collect_ok(self):
        code, info, err = self.collect()
        self.assertEqual(code, 0, err)
        return info

    def apply_checked(self):
        """Apply the patch to a lead copy; nothing outside that copy may change."""
        if not shutil.which("patch"):
            return
        box = self.tmp_path / "box"
        box.mkdir()
        (box / "sentinel").write_text("keep\n")
        work = box / "lead"
        shutil.copytree(self.lead, work)
        before = snapshot(box)
        before_outer = snapshot(self.tmp_path / "vm")
        done = subprocess.run(["patch", "-p1", "-d", str(work), "-i", str(self.out)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        after = snapshot(box)
        self.assertEqual({k for k in after if not k.startswith("lead")},
                         {k for k in before if not k.startswith("lead")})
        self.assertEqual(after["sentinel"], before["sentinel"])
        self.assertEqual(snapshot(self.tmp_path / "vm"), before_outer)
        self.assertFalse((self.tmp_path / "pwn").exists())
        for rel in before:
            if rel.startswith("lead/.git"):
                self.assertEqual(after.get(rel), before[rel])


class CollectNameTests(Base):
    def test_bad_names_rejected(self):
        self.export()
        names = [
            "ok.txt\n--- a\n+++ ..pwn",
            "x\r\n", "sp ace.txt", "tab\tname", "-dash", "bs\\x", "uni\u00e9.txt",
            "evil.py x", "semi;colon", "back`tick",
        ]
        for name in names:
            (self.copy / name).write_text("pwned\n")
        (self.copy / "good.txt").write_text("fine\n")
        info = self.collect_ok()
        self.assertEqual(info["added"], ["good.txt"])
        rejected = {item["path"] for item in info["rejected"]}
        for name in names:
            self.assertIn(repr(name), rejected)
        patch = self.out.read_text()
        self.assertNotIn("pwned", patch)
        self.assertNotIn("pwn", patch.replace("pwned", ""))
        self.assertEqual([l for l in patch.splitlines() if l.startswith(("--- ", "+++ "))],
                         ["--- /dev/null", "+++ b/good.txt"])
        for line in patch.splitlines():
            if line.startswith(("--- ", "+++ ")):
                self.assertNotRegex(line, r"[\r\t]")
        self.apply_checked()

    def test_dotdot_and_absolute_looking_names(self):
        self.export()
        (self.copy / "..a").write_text("ok\n")        # legal name, only a leading ..
        (self.copy / "-lead").write_text("x\n")
        (self.copy / "sub").mkdir()
        (self.copy / "sub" / "..b").write_text("ok\n")
        info = self.collect_ok()
        self.assertEqual(sorted(info["added"]), ["..a", "sub/..b"])
        self.assertEqual([r["path"] for r in info["rejected"]], [repr("-lead")])
        self.assertFalse(vm_workspace.bad_rel("a/b") is not None)
        for bad in ("/abs", "../x", "a/../b", "a//b", "./a", "a/.", "~x\\", ""):
            self.assertIsNotNone(vm_workspace.bad_rel(bad), bad)

    def test_length_limits(self):
        self.assertIsNotNone(vm_workspace.bad_component("a" * 256))
        self.assertIsNone(vm_workspace.bad_component("a" * 255))
        self.assertEqual(vm_workspace.bad_rel("/".join(["a" * 100] * 11)), "path too long")

    def test_header_assertion(self):
        with self.assertRaises(vm_workspace.WorkspaceError):
            vm_workspace._diff_text("a\nb", None, "x\n")
        with self.assertRaises(vm_workspace.WorkspaceError):
            vm_workspace._diff_text("a\tb", "x\n", "y\n")
        with self.assertRaises(vm_workspace.WorkspaceError):
            vm_workspace._diff_text("a\rb", None, "y\n")

    def test_excluded_case_and_unicode_variants(self):
        self.export()
        for name in (".Git", ".JJ", "__PYCACHE__", "__Pycache__"):
            (self.copy / name).mkdir()
            (self.copy / name / "config").write_text("[core]\nfsmonitor=x\n")
        (self.copy / ".GIT").write_text("file\n")
        (self.copy / ".jj").mkdir()          # exact name: silently excluded
        (self.copy / ".jj" / "x").write_text("x\n")
        (self.copy / "__pycache__").mkdir()
        (self.copy / "__pycache__" / "a.pyc").write_text("x\n")
        (self.copy / "pkg" / ".gIt").mkdir()
        (self.copy / "pkg" / ".gIt" / "hooks").write_text("x\n")
        # NFD variant of an excluded name: compare forms (Kelvin sign casefolds to k)
        kelvin = ".\u212ait"  # not git; guard that normal names are not over-matched
        self.assertFalse(vm_workspace.is_excluded_variant(".gitignore"))
        self.assertTrue(vm_workspace.is_excluded_variant(".GIT"))
        self.assertTrue(vm_workspace.is_excluded_variant(unicodedata.normalize("NFD", ".git")))
        self.assertTrue(vm_workspace.is_excluded_variant("\uff0egit"))  # fullwidth dot (NFKC)
        info = self.collect_ok()
        paths = {item["path"] for item in info["rejected"]}
        self.assertTrue({".Git", ".JJ", "__PYCACHE__", "__Pycache__", ".GIT", "pkg/.gIt"} <= paths)
        patch = self.out.read_text()
        self.assertNotIn("config", patch)
        self.assertNotIn("hooks", patch)
        self.assertEqual(info["added"], [])

    def test_nfd_name_rejected(self):
        self.export()
        (self.copy / unicodedata.normalize("NFD", "caf\u00e9.txt")).write_text("x\n")
        (self.copy / "\uff0egit").mkdir()
        info = self.collect_ok()
        self.assertEqual(len(info["rejected"]), 2)
        self.assertEqual(self.out.read_text(), "")

    def test_lead_excluded_variant_skipped(self):
        (self.lead / ".GIT2").mkdir()
        (self.lead / ".Git").mkdir()
        (self.lead / ".Git" / "x").write_text("x\n")
        self.tracked.append(".Git/x")  # the lead side is driven by the tracked list only
        self.export()
        info = self.collect_ok()
        self.assertIn({"path": ".Git/x", "reason": "lead tracked: excluded name"}, info["skipped"])
        self.assertNotIn(".Git/x", self.out.read_text())

    def test_casefold_collisions(self):
        self.export()
        (self.copy / "New.txt").write_text("1\n")
        (self.copy / "new.TXT").write_text("2\n")       # collides with New.txt
        (self.copy / "a.txt").unlink()
        (self.copy / "A.txt").write_text("changed\n")   # collides with lead a.txt
        shutil.rmtree(self.copy / "pkg")
        (self.copy / "PKG").mkdir()
        (self.copy / "PKG" / "b.py").write_text("print(2)\n")  # dir collides with lead pkg
        info = self.collect_ok()
        kinds = {item["path"]: item["kind"] for item in info["rejected"]}
        self.assertEqual(kinds["New.txt"], "case collision")
        self.assertEqual(kinds["new.TXT"], "case collision")
        self.assertEqual(kinds["A.txt"], "case collision with lead")
        self.assertEqual(kinds["PKG"], "case collision with lead")
        patch = self.out.read_text()
        self.assertNotIn("changed", patch)
        self.assertNotIn("print(2)", patch)
        self.assertNotIn("New", patch)


class SymlinkRaceTests(Base):
    def test_intermediate_dir_swapped_to_symlink(self):
        self.export()
        (self.copy / "d").mkdir()
        (self.copy / "d" / "f.txt").write_text("harmless\n")
        outside = self.tmp_path / "hostdir"
        outside.mkdir()
        (outside / "f.txt").write_text("HOST-SECRET\n")
        calls = []

        def swap(side, rel):
            calls.append((side, rel))
            if side == "vm" and rel == "d/f.txt" and (self.copy / "d").is_dir() \
                    and not (self.copy / "d").is_symlink():
                shutil.rmtree(self.copy / "d")
                (self.copy / "d").symlink_to(outside)

        with mock.patch.object(vm_workspace, "_before_open", swap):
            info = self.collect_ok()
        self.assertIn(("vm", "d/f.txt"), calls)
        self.assertNotIn("HOST-SECRET", self.out.read_text())
        self.assertNotIn("d/f.txt", info["added"])
        self.assertIn("d/f.txt", [r["path"] for r in info["rejected"]])

    def test_file_swapped_to_other_inode_or_symlink(self):
        self.export()
        secret = self.tmp_path / "secret.txt"
        secret.write_text("HOST-SECRET\n")

        def swap(side, rel):
            if side == "vm" and rel == "a.txt":
                os.unlink(self.copy / "a.txt")
                (self.copy / "a.txt").symlink_to(secret)
            if side == "vm" and rel == "pkg/b.py":
                os.unlink(self.copy / "pkg" / "b.py")
                (self.copy / "pkg" / "b.py").write_text("print('replaced')\n")  # new inode

        (self.copy / "a.txt").write_text("edited\n")
        (self.copy / "pkg" / "b.py").write_text("print('edited')\n")
        with mock.patch.object(vm_workspace, "_before_open", swap):
            info = self.collect_ok()
        patch = self.out.read_text()
        self.assertNotIn("HOST-SECRET", patch)
        self.assertNotIn("replaced", patch)
        self.assertEqual(info["changed"], [])
        self.assertEqual(sorted(r["path"] for r in info["rejected"]), ["a.txt", "pkg/b.py"])

    def test_vm_root_replaced_by_symlink(self):
        self.export()
        other = self.tmp_path / "other"
        other.mkdir()
        (other / "x.txt").write_text("HOST\n")
        real = vm_workspace.vm_copy_path

        def racing(name):
            dest = real(name)
            shutil.rmtree(dest)
            dest.symlink_to(other)
            return dest

        with mock.patch.object(vm_workspace, "vm_copy_path", racing):
            code, info, err = self.collect()
        self.assertEqual(code, 2)
        self.assertFalse(self.out.exists())


class CapTests(Base):
    def assert_no_patch(self, code, err, text):
        self.assertEqual(code, 2)
        self.assertIn(text, err)
        self.assertFalse(self.out.exists())
        self.assertFalse(self.out.with_name("x.patch.tmp").exists())

    def test_entry_cap(self):
        self.export()
        for i in range(10):
            (self.copy / f"f{i}.txt").write_text("x\n")
        with mock.patch.object(vm_workspace, "MAX_ENTRIES", 8):
            code, _, err = self.collect()
        self.assert_no_patch(code, err, "entries")

    def test_depth_cap(self):
        self.export()
        deep = self.copy
        for i in range(6):
            deep = deep / "d"
        deep.mkdir(parents=True)
        (deep / "f.txt").write_text("x\n")
        with mock.patch.object(vm_workspace, "MAX_DEPTH", 4):
            code, _, err = self.collect()
        self.assert_no_patch(code, err, "nesting")

    def test_total_bytes_cap(self):
        self.export()
        (self.copy / "big1.txt").write_text("x" * 600)
        (self.copy / "big2.txt").write_text("y" * 600)
        with mock.patch.object(vm_workspace, "MAX_TOTAL_BYTES", 1000):
            code, _, err = self.collect()
        self.assert_no_patch(code, err, "MiB")

    def test_defaults(self):
        self.assertEqual((vm_workspace.MAX_ENTRIES, vm_workspace.MAX_DEPTH,
                          vm_workspace.MAX_TOTAL_BYTES), (20000, 64, 64 * 1024 * 1024))


class RejectedDirTests(Base):
    def test_rejected_dir_no_removal_hunks(self):
        self.export()
        shutil.rmtree(self.copy / "pkg")
        (self.copy / "pkg").symlink_to(self.tmp_path)
        info = self.collect_ok()
        self.assertEqual(info["removed"], [])
        self.assertNotIn("pkg", self.out.read_text())
        self.assertIn({"path": "pkg/b.py", "reason": "under rejected VM path"}, info["skipped"])
        self.assertEqual(info["rejected"], [{"path": "pkg", "kind": "symlink"}])

    def test_case_variant_dir_skips_lead_files(self):
        self.export()
        shutil.rmtree(self.copy / "pkg")
        (self.copy / "Pkg").mkdir()
        (self.copy / "Pkg" / "b.py").write_text("x\n")
        info = self.collect_ok()
        self.assertEqual(info["removed"], [])
        self.assertEqual(self.out.read_text(), "")

    def test_good_patch_applies_cleanly(self):
        self.export()
        (self.copy / "a.txt").write_text("one\ntwo\n")
        (self.copy / "pkg" / "new.py").write_text("n = 1\n")
        (self.copy / "pkg" / "b.py").unlink()
        info = self.collect_ok()
        self.assertEqual((info["changed"], info["added"], info["removed"]),
                         (["a.txt"], ["pkg/new.py"], ["pkg/b.py"]))
        self.apply_checked()


class ExportTests(Base):
    def test_export_uses_injected_tracked_list(self):
        info = self.export()
        self.assertEqual(info["files"], 2)
        self.assertTrue((self.copy / "a.txt").is_file())
        self.assertFalse((self.copy / "untracked.env").exists())
        self.assertFalse((self.copy / ".git").exists())

    def test_export_skips_unsafe_and_excluded_tracked(self):
        (self.lead / "sp ace.txt").write_text("x\n")
        (self.lead / ".Git").mkdir()
        (self.lead / ".Git" / "config").write_text("x\n")
        self.tracked += ["sp ace.txt", ".Git/config", "../escape", "gone.txt"]
        info = self.export()
        self.assertEqual(info["files"], 2)
        self.assertEqual(len(info["skipped"]), 4)
        self.assertFalse((self.copy / ".Git").exists())
        self.assertFalse((self.copy / "sp ace.txt").exists())
        self.assertFalse((self.tmp_path / "escape").exists())

    def test_export_tracked_symlink_skipped(self):
        (self.lead / "ln").symlink_to("a.txt")
        self.tracked.append("ln")
        code, out, err = self.cli("export", "--src", str(self.lead), "--name", "w1")
        self.assertEqual(code, 0, err)
        self.assertFalse(os.path.lexists(self.root / "w1" / "ln"))
        self.assertIn("tracked symlink", out)

    def test_export_error_when_jj_unavailable(self):
        with mock.patch.object(vm_workspace, "list_tracked", vm_workspace.default_tracked_files), \
                mock.patch.object(vm_workspace.subprocess, "run", side_effect=FileNotFoundError("jj")):
            code, _, err = self.cli("export", "--src", str(self.lead), "--name", "w1")
        self.assertEqual(code, 2)
        self.assertIn("jj file list", err)
        self.assertFalse((self.root / "w1").exists())  # no fallback to copying everything

    def test_default_lister_parses_jj_output(self):
        done = mock.Mock(returncode=0, stdout="a.txt\npkg/b.py\n", stderr="")
        with mock.patch.object(vm_workspace.subprocess, "run", return_value=done) as run:
            self.assertEqual(vm_workspace.default_tracked_files(self.lead), ["a.txt", "pkg/b.py"])
        self.assertEqual(run.call_args.args[0], ["jj", "file", "list"])
        bad = mock.Mock(returncode=1, stdout="", stderr="no repo")
        with mock.patch.object(vm_workspace.subprocess, "run", return_value=bad):
            with self.assertRaises(vm_workspace.WorkspaceError):
                vm_workspace.default_tracked_files(self.lead)


class SandboxTests(Base):
    def test_opt_out_without_reason_raises(self):
        for reason in (None, "", "   "):
            with self.assertRaises(sandbox.SandboxConfigError):
                with contextlib.redirect_stderr(io.StringIO()):
                    sandbox.opt_out("x.py", reason)
        self.assertFalse((self.tmp_path / "state" / "sandbox-optout.log").exists())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sandbox.opt_out("x.py", "because"), "because")

    def test_log_dir_casefold_under_root(self):
        state = Path(str(self.root).upper()) / "state" if str(self.root).upper() != str(self.root) else None
        self.assertTrue(sandbox.under_root(self.root / "x", self.root))
        self.assertTrue(sandbox.under_root(Path(str(self.root).swapcase()) / "x", self.root))
        self.assertFalse(sandbox.under_root(self.tmp_path / "other", self.root))
        os.environ["REX_TEAM_STATE_DIR"] = str(Path(str(self.root).swapcase()) / "st")
        with self.assertRaises(sandbox.SandboxConfigError):
            sandbox.record_opt_out("x.py", "r")

    def test_collect_out_casefold_under_root(self):
        self.export()
        bad = Path(str(self.root).swapcase()) / "p.patch"
        code, _, err = self.cli("collect", "--src", str(self.lead), "--name", "w1", "--out", str(bad))
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "p.patch").exists())


class ReadinessIoTests(unittest.TestCase):
    def test_readiness_uses_rexio(self):
        calls = []
        runner = lambda command, **kw: calls.append(command) or mock.Mock(stdout="out")
        rex_readiness.send(runner, "rex", "s", "p", "hi")
        rex_readiness.key(runner, "rex", "s", "p")
        self.assertEqual(rex_readiness.capture(runner, "rex", "s", "p"), "out")
        self.assertEqual([c[1] for c in calls], ["send", "send-key", "capture"])
        self.assertNotIn("_run", rex_readiness.send.__code__.co_names)
        def boom(command, **kw):
            raise OSError("x")
        with self.assertRaises(rex_readiness.ReadinessError):
            rex_readiness.send(boom, "rex", "s", "p", "hi")


if __name__ == "__main__":
    unittest.main()
