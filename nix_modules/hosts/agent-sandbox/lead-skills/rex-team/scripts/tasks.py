#!/usr/bin/env python3
"""SQLite task store for the lead. See references/tasks.md.

Keep this file free of launch and result scripts, so that it can move to its
own skill. Its only link to rex-team is db_path().
"""

import argparse
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
ISSUE = re.compile(r"[\w.-]+/[\w.-]+#\d+", re.ASCII)
COMMIT = re.compile(r"[0-9a-f]{7,64}|[k-z]{8,32}")  # git hex or jj change id

SCHEMA = (
    """CREATE TABLE task(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        repo TEXT NOT NULL,
        issue TEXT,
        title TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open'
            CHECK(status IN ('open','claimed','done','dropped')),
        owner TEXT,
        claimed_at TEXT,
        result_path TEXT,
        commit_id TEXT,
        test_cmd TEXT,
        test_exit INTEGER,
        reason TEXT,
        CHECK(status <> 'done' OR commit_id IS NOT NULL
              OR (test_cmd IS NOT NULL AND test_exit IS 0))
    )""",
    """CREATE TABLE dep(
        task INTEGER NOT NULL REFERENCES task(id),
        needs INTEGER NOT NULL REFERENCES task(id),
        PRIMARY KEY(task, needs),
        CHECK(task <> needs)
    )""",
    # Every task that a task needs, directly or through other tasks.
    """CREATE VIEW ancestor AS
        WITH RECURSIVE up(task, needs) AS (
            SELECT task, needs FROM dep
            UNION SELECT up.task, d.needs FROM up JOIN dep d ON d.task = up.needs)
        SELECT task, needs FROM up""",
    """CREATE VIEW ready AS SELECT * FROM task t WHERE t.status = 'open'
        AND NOT EXISTS (SELECT 1 FROM ancestor a JOIN task n ON n.id = a.needs
                        WHERE a.task = t.id AND n.status <> 'done')""",
)


class Refused(Exception):
    """The command breaks a rule; nothing was changed."""


def db_path():
    """Return the database path; refuse any place that a worker can write."""
    from sandbox import (VM_ROOT, host_root, result_dir, state_dir, under_root,
                         vm_lead)

    path = state_dir().absolute() / "tasks.db"
    roots = [host_root(), Path("~/agent-work").expanduser(), Path(VM_ROOT)]
    if vm_lead():  # places in the VM that agent or judge can write
        roots += [result_dir(), *map(Path, ("/tmp", "/var/tmp", "/dev/shm", "/home/agent"))]
    for root in roots:
        # samefile also catches a second spelling, such as a macOS firmlink.
        if under_root(path, root) or (root.exists() and any(
                p.exists() and os.path.samefile(p, root)
                for p in Path(os.path.realpath(path)).parents)):
            raise Refused(f"{path} is under {root}, which workers can write")
    return path


def connect():
    path = db_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    con = sqlite3.connect(path, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def migrate(con):
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        for statement in SCHEMA:
            con.execute(statement)
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif version != SCHEMA_VERSION:
        raise Refused(f"unknown schema version {version}; update tasks.py")


def get(con, task):
    row = con.execute("SELECT * FROM task WHERE id = ?", (task,)).fetchone()
    if row is None:
        raise Refused(f"no task {task}")
    return row


def update(con, task, **fields):
    columns = ", ".join(f"{name} = ?" for name in fields)
    con.execute(f"UPDATE task SET {columns} WHERE id = ?", (*fields.values(), task))


def public(row):
    data = dict(row)
    data["claim_age_s"] = None
    if data["claimed_at"] and data["status"] == "claimed":
        age = datetime.now(timezone.utc) - datetime.fromisoformat(data["claimed_at"])
        data["claim_age_s"] = int(age.total_seconds())
    return data


def require_claim(row, owner):
    if row["status"] != "claimed" or row["owner"] != owner:
        raise Refused(f"task {row['id']} is not claimed by {owner}")


def add_dep(con, task, needs):
    if get(con, task)["status"] not in ("open", "claimed"):
        raise Refused(f"task {task} is finished")
    if get(con, needs)["status"] == "dropped":
        raise Refused(f"task {needs} is dropped")
    cycle = con.execute(
        """WITH RECURSIVE up(id) AS (
               VALUES(?) UNION SELECT d.needs FROM dep d JOIN up ON d.task = up.id)
           SELECT 1 FROM up WHERE id = ?""",
        (needs, task),
    ).fetchone()
    if cycle:
        raise Refused(f"{task} needs {needs} would make a cycle")
    con.execute("INSERT OR IGNORE INTO dep VALUES(?, ?)", (task, needs))


def dependents(con, task, statuses):
    marks = ", ".join("?" for _ in statuses)
    return [r[0] for r in con.execute(
        f"""SELECT t.id FROM ancestor a JOIN task t ON t.id = a.task
            WHERE a.needs = ? AND t.status IN ({marks}) ORDER BY t.id""",
        (task, *statuses),
    )]


def cmd_add(con, args):
    if args.issue and not ISSUE.fullmatch(args.issue):
        raise Refused("--issue must be owner/repo#number")
    if not args.repo.strip() or not args.title.strip():
        raise Refused("--repo and --title must not be empty")
    task = con.execute(
        "INSERT INTO task(repo, issue, title) VALUES(?, ?, ?)",
        (args.repo, args.issue, args.title),
    ).lastrowid
    for needs in args.needs:
        add_dep(con, task, needs)
    return public(get(con, task))


def cmd_dep(con, args):
    add_dep(con, args.task, args.needs)
    return public(get(con, args.task))


def cmd_ready(con, args):
    rows = con.execute("SELECT * FROM ready WHERE repo = ? ORDER BY id", (args.repo,))
    return [public(r) for r in rows]


def cmd_claim(con, args):
    sql, params = "SELECT id FROM ready WHERE repo = ?", [args.repo]
    if args.id is not None:
        sql, params = sql + " AND id = ?", params + [args.id]
    row = con.execute(sql + " ORDER BY id LIMIT 1", params).fetchone()
    if row is None:
        return None
    update(con, row["id"], status="claimed", owner=args.owner,
           claimed_at=datetime.now(timezone.utc).isoformat())
    return public(get(con, row["id"]))


def cmd_attach(con, args):
    require_claim(get(con, args.task), args.owner)
    update(con, args.task, result_path=args.result_path)
    return public(get(con, args.task))


def cmd_done(con, args):
    require_claim(get(con, args.task), args.owner)
    unfinished = [r[0] for r in con.execute(
        """SELECT n.id FROM ancestor a JOIN task n ON n.id = a.needs
           WHERE a.task = ? AND n.status <> 'done' ORDER BY n.id""", (args.task,))]
    if unfinished:
        raise Refused(f"task {args.task} needs unfinished tasks {unfinished}")
    if args.commit and not COMMIT.fullmatch(args.commit):
        raise Refused("--commit must be a commit id or a jj change id")
    tested = bool(args.test_cmd and args.test_cmd.strip()) and args.test_exit == 0
    if (args.test_cmd is not None or args.test_exit is not None) and not tested:
        raise Refused("give both --test-cmd and --test-exit 0")
    if not (args.commit or tested):
        raise Refused("done needs --commit, or --test-cmd with --test-exit 0")
    update(con, args.task, status="done", commit_id=args.commit,
           test_cmd=args.test_cmd, test_exit=args.test_exit)
    return public(get(con, args.task))


def cmd_release(con, args):
    row = get(con, args.task)
    if row["status"] != "claimed":
        raise Refused(f"task {args.task} is not claimed")
    if row["owner"] != args.owner and not (args.force and args.reason):
        raise Refused(f"claimed by {row['owner']}; needs --force and --reason")
    # result_path stays, so the next lead can read what the last worker did.
    update(con, args.task, status="open", owner=None, claimed_at=None, reason=args.reason)
    return public(get(con, args.task))


def cmd_reopen(con, args):
    if get(con, args.task)["status"] not in ("done", "dropped"):
        raise Refused(f"task {args.task} is not finished")
    dropped = [r[0] for r in con.execute(
        """SELECT n.id FROM dep d JOIN task n ON n.id = d.needs
           WHERE d.task = ? AND n.status = 'dropped' ORDER BY n.id""", (args.task,))]
    if dropped:
        raise Refused(f"task {args.task} needs dropped tasks {dropped}; reopen them first")
    update(con, args.task, status="open", owner=None, claimed_at=None,
           commit_id=None, test_cmd=None, test_exit=None, reason=args.reason)
    affected = dependents(con, args.task, ("claimed", "done"))
    return {**public(get(con, args.task)), "affected": affected}


def cmd_drop(con, args):
    if get(con, args.task)["status"] != "open":
        raise Refused("only an open task can be dropped; release or reopen it first")
    needed_by = dependents(con, args.task, ("open", "claimed", "done"))
    if needed_by:
        raise Refused(f"tasks {needed_by} need {args.task}")
    update(con, args.task, status="dropped", reason=args.reason)
    return public(get(con, args.task))


def code_span(text):
    """One line of inline code: GitHub makes no mention, link or close from it."""
    clean = "".join(c if c.isprintable() else " " for c in text).replace("`", "'")
    return f"`{' '.join(clean.split())}`"


def cmd_list(con, args):
    if args.markdown and not args.issue:
        raise Refused("--markdown needs --issue")
    where, params = [], []
    for column in ("repo", "issue"):
        if getattr(args, column):
            where.append(f"{column} = ?")
            params.append(getattr(args, column))
    sql = "SELECT * FROM task" + (" WHERE " + " AND ".join(where) if where else "")
    rows = [public(r) for r in con.execute(sql + " ORDER BY id", params)]
    if not args.markdown:
        return rows
    lines = []
    for row in rows:
        box = "x" if row["status"] == "done" else " "
        commit = f" {row['commit_id']}" if row["commit_id"] else ""
        lines.append(f"- [{box}] task {row['id']} {code_span(row['title'])}"
                     f" ({row['status']}){commit}")
    return "\n".join(lines)


def filled(text):
    if not text.strip():
        raise argparse.ArgumentTypeError("must not be blank")
    return text


def parser():
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = top.add_subparsers(dest="command", required=True)

    def command(name, func, task=False):
        item = sub.add_parser(name)
        item.set_defaults(func=func)
        if task:
            item.add_argument("task", type=int)
        return item

    add = command("add", cmd_add)
    add.add_argument("--repo", required=True)
    add.add_argument("--title", required=True)
    add.add_argument("--issue")
    add.add_argument("--needs", type=int, action="append", default=[])
    command("dep", cmd_dep, True).add_argument("--needs", type=int, required=True)
    command("ready", cmd_ready).add_argument("--repo", required=True)
    claim = command("claim", cmd_claim)
    claim.add_argument("--repo", required=True)
    claim.add_argument("--owner", type=filled, required=True)
    claim.add_argument("--id", type=int)
    attach = command("attach", cmd_attach, True)
    attach.add_argument("--owner", type=filled, required=True)
    attach.add_argument("--result-path", required=True)
    done = command("done", cmd_done, True)
    done.add_argument("--owner", type=filled, required=True)
    done.add_argument("--commit")
    done.add_argument("--test-cmd")
    done.add_argument("--test-exit", type=int)
    release = command("release", cmd_release, True)
    release.add_argument("--owner", type=filled, required=True)
    release.add_argument("--force", action="store_true")
    release.add_argument("--reason", type=filled)
    for name, func in (("reopen", cmd_reopen), ("drop", cmd_drop)):
        command(name, func, True).add_argument("--reason", type=filled, required=True)
    listing = command("list", cmd_list)
    listing.add_argument("--repo")
    listing.add_argument("--issue")
    listing.add_argument("--markdown", action="store_true")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        con = connect()
        try:
            # One write lock for each command: checks and changes are atomic.
            con.execute("BEGIN IMMEDIATE")
            migrate(con)
            output = args.func(con, args)
            con.execute("COMMIT")
        finally:
            con.close()  # an open transaction rolls back
    except (Refused, ValueError, OverflowError, OSError, sqlite3.Error) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if output is None:
        print("nothing to claim", file=sys.stderr)
        return 1
    print(output if isinstance(output, str) else json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
