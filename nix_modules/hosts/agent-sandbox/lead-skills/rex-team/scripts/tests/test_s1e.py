import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_s1d
import vm_workspace


class Lead(test_s1d.Base):
    def paths(self, info, key="rejected"):
        return {(item["path"], item.get("kind")) for item in info[key]}

    def test_untracked_lead_dir_rejected(self):
        (self.lead / ".venv" / "lib").mkdir(parents=True)
        (self.lead / ".venv" / "lib" / "keep.txt").write_text("k\n")
        self.export()
        (self.copy / ".venv").mkdir()  # name rule: leading dot is fine for the walk
        (self.copy / ".venv" / "evil.pth").write_text("import os\n")
        (self.copy / "cache").mkdir()
        self.tracked_before = list(self.tracked)
        (self.lead / "cache").mkdir()
        (self.lead / "cache" / "u.txt").write_text("u\n")
        (self.copy / "cache" / "evil.pth").write_text("x\n")
        (self.copy / "cache" / "new").mkdir()
        (self.copy / "cache" / "new" / "y.txt").write_text("y\n")
        info = self.collect_ok()
        self.assertIn((".venv", "untracked lead dir"), self.paths(info))
        self.assertIn(("cache", "untracked lead dir"), self.paths(info))
        patch = self.out.read_text()
        self.assertNotIn("evil.pth", patch)
        self.assertNotIn("cache/", patch)

    def test_lead_symlinked_dir_rejected_and_nothing_escapes(self):
        outside = self.tmp_path / "outside"
        outside.mkdir()
        os.symlink(outside, self.lead / "cache")
        self.export()
        (self.copy / "cache").mkdir()
        (self.copy / "cache" / "evil.pth").write_text("import os\n")
        (self.copy / "new.txt").write_text("fine\n")
        info = self.collect_ok()
        self.assertIn(("cache", "lead symlink"), self.paths(info))
        self.assertNotIn("evil.pth", self.out.read_text())
        self.assertIn("new.txt", info["added"])
        if shutil.which("patch"):
            box = self.tmp_path / "box"
            box.mkdir()
            work = box / "lead"
            shutil.copytree(self.lead, work, symlinks=True)
            (box / "outside").mkdir()
            os.remove(work / "cache")
            os.symlink("../outside", work / "cache")
            done = subprocess.run(["patch", "-p1", "-d", str(work), "-i", str(self.out)],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(os.listdir(box / "outside"), [])
            self.assertEqual(os.listdir(outside), [])

    def test_new_dir_and_tracked_dir_allowed(self):
        self.export()
        (self.copy / "fresh" / "deep").mkdir(parents=True)
        (self.copy / "fresh" / "deep" / "n.txt").write_text("n\n")
        (self.copy / "pkg" / "c.py").write_text("print(2)\n")
        info = self.collect_ok()
        self.assertEqual(sorted(info["added"]), ["fresh/deep/n.txt", "pkg/c.py"])
        self.assertEqual(info["rejected"], [])
        self.apply_checked()

    def test_type_change_rejected(self):
        self.export()
        (self.copy / "a.txt").unlink()
        (self.copy / "a.txt").mkdir()
        (self.copy / "a.txt" / "inner.txt").write_text("i\n")
        shutil.rmtree(self.copy / "pkg")
        (self.copy / "pkg").write_text("now a file\n")
        info = self.collect_ok()
        self.assertEqual(self.paths(info), {("a.txt", "type changed"), ("pkg", "type changed")})
        self.assertEqual(self.out.read_text(), "")
        self.assertEqual(info["removed"], [])
        self.assertEqual(info["added"], [])

    def test_untracked_lead_file_collision_rejected(self):
        self.export()
        (self.copy / "untracked.env").write_text("X=1\n")
        info = self.collect_ok()
        self.assertIn(("untracked.env", "untracked lead file"), self.paths(info))
        self.assertEqual(self.out.read_text(), "")

    def test_large_untracked_dir_does_not_hit_cap(self):
        big = self.lead / "node_modules"
        big.mkdir()
        for i in range(30):
            (big / f"f{i}").write_text("x\n")
        self.export()
        with mock.patch.object(vm_workspace, "MAX_ENTRIES", 20):
            info = self.collect_ok()
        self.assertEqual(info["rejected"], [])

    def test_json_names_use_one_rule(self):
        self.tracked.append("bad name.txt")
        (self.lead / "bad name.txt").write_text("x\n")
        self.tracked.append("gone.txt")
        info = self.export()
        self.assertIn({"path": "'bad name.txt'", "reason": "tracked: bad name"}, info["skipped"])
        self.assertIn({"path": "gone.txt", "reason": "tracked but missing"}, info["skipped"])


class Export(test_s1d.Base):
    def test_staging_not_in_root_and_cleaned(self):
        seen = []
        real = vm_workspace._before_rename
        with mock.patch.object(vm_workspace, "_before_rename",
                               lambda staging, dest: seen.append((staging, dest))):
            self.export()
        staging, dest = seen[0]
        self.assertEqual(Path(staging).parent, self.root.parent)
        self.assertTrue(Path(staging).name.startswith(".rex-team-staging-"))
        self.assertFalse(Path(staging).exists())
        self.assertEqual(sorted(os.listdir(self.root)), ["w1"])
        self.assertEqual((self.root / "w1" / "pkg" / "b.py").read_text(), "print(1)\n")
        self.assertEqual(oct((self.root / "w1").stat().st_mode & 0o777), "0o755")

    def test_planted_dest_during_export_fails(self):
        victim = self.tmp_path / "victim"
        victim.mkdir()

        def plant(staging, dest):
            Path(dest).mkdir()
            os.symlink(victim, Path(dest) / "pkg")
            os.symlink(victim / "a.txt", Path(dest) / "a.txt")

        with mock.patch.object(vm_workspace, "_before_rename", plant):
            code, out, err = self.cli("export", "--src", str(self.lead), "--name", "w1")
        self.assertEqual(code, 2, err)
        self.assertEqual(os.listdir(victim), [])
        self.assertFalse((self.tmp_path / "victim" / "a.txt").exists())
        left = [n for n in os.listdir(self.root.parent) if n.startswith(".rex-team-staging-")]
        self.assertEqual(left, [])

    def test_error_removes_staging(self):
        with mock.patch.object(vm_workspace, "_write_tree", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                vm_workspace.export(str(self.lead), "w1")
        self.assertEqual([n for n in os.listdir(self.root.parent) if n.startswith(".rex-team")], [])
        self.assertFalse((self.root / "w1").exists())


if __name__ == "__main__":
    unittest.main()
