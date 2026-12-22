"""Task store CLI: claims, evidence, dependencies, recovery and path guard."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "tasks.py"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("REX_TEAM_")}
        self.env["REX_TEAM_STATE_DIR"] = str(self.tmp / "state")
        self.env["REX_TEAM_AGENT_WORK"] = str(self.tmp / "vmroot")
        self.db = self.tmp / "state" / "tasks.db"

    def popen(self, *args, env=None):
        return subprocess.Popen(
            [sys.executable, "-s", "-B", str(SCRIPT), *map(str, args)],
            env=env or self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )

    def cli(self, *args, code=0, env=None):
        proc = self.popen(*args, env=env)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, code, f"{args}: {out}{err}")
        return out

    def add(self, title="t", repo="r", *extra):
        return json.loads(self.cli("add", "--repo", repo, "--title", title, *extra))["id"]

    def claim(self, owner="a", repo="r", code=0):
        out = self.cli("claim", "--repo", repo, "--owner", owner, code=code)
        return json.loads(out)["id"] if code == 0 else None

    def done(self, task, owner="a", commit="abc1234"):
        self.cli("done", task, "--owner", owner, "--commit", commit)

    def row(self, task):
        rows = json.loads(self.cli("list"))
        return next(r for r in rows if r["id"] == task)

    def ready(self, repo="r"):
        return [r["id"] for r in json.loads(self.cli("ready", "--repo", repo))]


class ClaimTests(Base):
    def test_parallel_claims_never_share_a_task(self):
        ids = {self.add() for _ in range(4)}
        procs = [self.popen("claim", "--repo", "r", "--owner", f"o{i}") for i in range(8)]
        results = [(p.communicate(timeout=60), p.returncode) for p in procs]
        won = [json.loads(out)["id"] for (out, _), code in results if code == 0]
        self.assertEqual(sorted(won), sorted(ids))
        self.assertEqual(sorted(code for _, code in results), [0] * 4 + [1] * 4)

    def test_claim_is_limited_to_repo(self):
        self.add(repo="other")
        self.claim(code=1)

    def test_claim_records_owner_and_age(self):
        task = self.add()
        self.claim("mac-1")
        row = self.row(task)
        self.assertEqual((row["status"], row["owner"]), ("claimed", "mac-1"))
        self.assertGreaterEqual(row["claim_age_s"], 0)

    def test_release_needs_owner_or_force_with_reason(self):
        task = self.add()
        self.claim("a")
        self.cli("release", task, "--owner", "b", code=2)
        self.cli("release", task, "--owner", "b", "--force", code=2)
        self.cli("release", task, "--owner", "b", "--force", "--reason", "session died")
        self.assertEqual(self.ready(), [task])


class RecoveryTests(Base):
    def test_new_lead_finds_the_result_path(self):
        task = self.add()
        self.claim("a")
        self.cli("attach", task, "--owner", "a", "--result-path", "/x/result.md")
        self.assertEqual(self.row(task)["result_path"], "/x/result.md")

    def test_crash_in_a_write_leaves_a_usable_store(self):
        task = self.add()
        code = (
            "import os, sqlite3, sys\n"
            "con = sqlite3.connect(sys.argv[1], isolation_level=None)\n"
            "con.execute('BEGIN IMMEDIATE')\n"
            "con.execute(\"UPDATE task SET status='claimed'\")\n"
            "os._exit(9)\n"
        )
        subprocess.run([sys.executable, "-c", code, str(self.db)], check=False)
        self.assertEqual(self.claim(), task)


class EvidenceTests(Base):
    def test_done_needs_evidence(self):
        task = self.add()
        self.claim()
        self.cli("done", task, "--owner", "a", code=2)
        self.cli("done", task, "--owner", "a", "--test-cmd", "make t", code=2)
        self.cli("done", task, "--owner", "a", "--test-cmd", "make t", "--test-exit", "1", code=2)
        self.cli("done", task, "--owner", "a", "--commit", "it works", code=2)
        self.cli("done", task, "--owner", "a", "--test-cmd", "make t", "--test-exit", "0")

    def test_done_needs_the_claim_owner(self):
        task = self.add()
        self.cli("done", task, "--owner", "a", "--commit", "abc1234", code=2)
        self.claim("a")
        self.cli("done", task, "--owner", "b", "--commit", "abc1234", code=2)

    def test_reopen_clears_evidence_and_blocks_dependents(self):
        first = self.add()
        second = self.add("s", "r", "--needs", first)
        self.claim()
        self.done(first)
        self.assertEqual(self.ready(), [second])
        self.claim("b")
        out = json.loads(self.cli("reopen", first, "--reason", "review failed"))
        self.assertEqual(out["affected"], [second])
        self.assertIsNone(self.row(first)["commit_id"])
        self.assertEqual(self.ready(), [first])


class DependencyTests(Base):
    def test_blocked_task_is_not_ready(self):
        first = self.add()
        second = self.add()
        self.cli("dep", second, "--needs", first)
        self.assertEqual(self.ready(), [first])

    def test_cycles_and_unknown_tasks_are_refused(self):
        a, b, c = self.add(), self.add(), self.add()
        self.cli("dep", b, "--needs", a)
        self.cli("dep", c, "--needs", b)
        self.cli("dep", a, "--needs", c, code=2)
        self.cli("dep", a, "--needs", a, code=2)
        self.cli("dep", a, "--needs", 99, code=2)
        self.cli("add", "--repo", "r", "--title", "x", "--needs", 99, code=2)
        self.assertEqual(len(json.loads(self.cli("list"))), 3)

    def test_reopen_refuses_a_task_that_needs_a_dropped_task(self):
        first = self.add()
        second = self.add("s", "r", "--needs", first)
        self.cli("drop", second, "--reason", "no")
        self.cli("drop", first, "--reason", "no")
        self.cli("reopen", second, "--reason", "yes", code=2)
        self.cli("reopen", first, "--reason", "yes")
        self.cli("reopen", second, "--reason", "yes")

    def test_drop_refuses_a_task_that_others_need(self):
        first = self.add()
        second = self.add("s", "r", "--needs", first)
        self.cli("drop", first, "--reason", "no", code=2)
        self.cli("drop", second, "--reason", "no")
        self.cli("drop", first, "--reason", "no")
        self.cli("dep", self.add(), "--needs", first, code=2)


class JudgeFindingTests(Base):
    def test_done_refuses_unfinished_needs(self):
        first, second = self.add(), self.add()
        self.cli("claim", "--repo", "r", "--owner", "a", "--id", second)
        self.cli("dep", second, "--needs", first)
        self.cli("done", second, "--owner", "a", "--commit", "abc1234", code=2)

    def test_reopen_reaches_indirect_dependents(self):
        a = self.add()
        b = self.add("b", "r", "--needs", a)
        c = self.add("c", "r", "--needs", b)
        for task in (a, b):
            self.claim()
            self.done(task)
        out = json.loads(self.cli("reopen", a, "--reason", "wrong"))
        self.assertEqual(out["affected"], [b])
        self.assertEqual(self.ready(), [a])
        self.cli("claim", "--repo", "r", "--owner", "a", "--id", c, code=1)

    def test_affected_lists_every_level(self):
        a = self.add()
        b = self.add("b", "r", "--needs", a)
        c = self.add("c", "r", "--needs", b)
        for task in (a, b, c):
            self.claim()
            self.done(task)
        out = json.loads(self.cli("reopen", a, "--reason", "wrong"))
        self.assertEqual(out["affected"], [b, c])

    def test_claim_keeps_the_last_result_path(self):
        task = self.add()
        self.claim()
        self.cli("attach", task, "--owner", "a", "--result-path", "/x/result.md")
        self.cli("release", task, "--owner", "a")
        self.claim("b")
        self.assertEqual(self.row(task)["result_path"], "/x/result.md")

    def test_huge_id_is_refused_not_empty(self):
        self.cli("claim", "--repo", "r", "--owner", "a", "--id", "9" * 20, code=2)

    def test_blank_owner_and_reason_are_refused(self):
        task = self.add()
        self.cli("claim", "--repo", "r", "--owner", " ", code=2)
        self.claim("a")
        self.cli("release", task, "--owner", "x", "--force", "--reason", " ", code=2)

    def test_refuses_shared_places_in_vm_lead_mode(self):
        for state in ("/tmp/s", "/home/agent/s", "/var/lib/rex-judge/s"):
            proc = self.popen("list", env=dict(
                self.env, REX_TEAM_STATE_DIR=state, REX_TEAM_MODE="vm-lead"))
            _, err = proc.communicate(timeout=60)
            self.assertIn("which workers can write", err, state)

    def test_refuses_another_spelling_of_the_worker_root(self):
        root = self.tmp / "vmroot"
        root.mkdir()
        alias = Path("/System/Volumes/Data" + str(root))
        if not alias.exists():
            self.skipTest("no macOS firmlink for this folder")
        self.cli("list", code=2, env=dict(self.env, REX_TEAM_STATE_DIR=str(alias / "s")))


class ReportTests(Base):
    def test_markdown_escapes_titles_and_filters_by_issue(self):
        self.add("ping @team `x`\nCloses #4", "r", "--issue", "o/r#1")
        self.add("other", "r", "--issue", "o/r#2")
        text = self.cli("list", "--issue", "o/r#1", "--markdown")
        self.assertIn("`ping @team 'x' Closes #4`", text)
        self.assertNotIn("other", text)
        self.assertEqual(len(text.strip().splitlines()), 1)

    def test_markdown_needs_an_issue_and_issue_form_is_checked(self):
        self.cli("list", "--markdown", code=2)
        self.cli("add", "--repo", "r", "--title", "x", "--issue", "#1", code=2)


class PathGuardTests(Base):
    def refused(self, state, **extra):
        env = dict(self.env, REX_TEAM_STATE_DIR=str(state), **extra)
        self.cli("list", code=2, env=env)
        self.assertFalse((Path(state) / "tasks.db").exists())

    def test_refuses_the_worker_root(self):
        self.refused(self.tmp / "vmroot" / "s")

    def test_refuses_all_of_agent_work_on_the_mac(self):
        home = self.tmp / "home"
        self.refused(home / "agent-work" / "other", HOME=str(home))

    def test_refuses_work_in_vm_lead_mode(self):
        self.refused("/work/.state", REX_TEAM_MODE="vm-lead")

    def test_refuses_a_link_into_the_worker_root(self):
        (self.tmp / "vmroot").mkdir()
        (self.tmp / "state").mkdir()
        self.db.symlink_to(self.tmp / "vmroot" / "tasks.db")
        self.cli("list", code=2)

    def test_database_is_private(self):
        self.add()
        self.assertEqual(self.db.stat().st_mode & 0o777, 0o600)

    def test_newer_schema_is_refused(self):
        self.add()
        con = sqlite3.connect(self.db)
        con.execute("PRAGMA user_version=2")
        con.close()
        self.cli("list", code=2)


if __name__ == "__main__":
    unittest.main()
