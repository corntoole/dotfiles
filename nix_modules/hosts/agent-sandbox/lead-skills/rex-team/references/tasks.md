# Task store

`scripts/tasks.py` holds the small agent tasks of the factory. Only the lead runs it. Workers report through result files.

## Where each thing goes

| Record | Holds |
| --- | --- |
| GitHub issue | An outcome that a person tracks |
| Task | One agent slice |
| `memo` | Lessons. Never task status |
| Trello | Non-software work. No automation |

Make a slice into an issue when it must continue after its parent issue closes.

## Use

Run `python3 -s -E scripts/tasks.py <command>`. Output is JSON. Choose one `--owner` label for the session, and use it in each command.

| When | Command |
| --- | --- |
| Plan the slices | `add --repo R --title T [--issue owner/repo#N] [--needs ID]` |
| Add an order rule | `dep ID --needs ID` |
| See open work | `ready --repo R` |
| Before dispatch | `claim --repo R --owner O [--id ID]` |
| After `worker_result.py prepare` | `attach ID --owner O --result-path PATH` |
| After you verified the slice | `done ID --owner O --commit C`, or `--test-cmd CMD --test-exit 0` |
| Stop work on a slice | `release ID --owner O [--reason R]` |
| A finished slice was wrong | `reopen ID --reason R` |
| A slice is not necessary | `drop ID --reason R` |
| Look at all tasks | `list [--repo R] [--issue KEY]` |
| Report to GitHub | `list --issue KEY --markdown` |

Exit codes: `0` done, `1` no task to claim, `2` refused and nothing changed.

## Rules

- `done` records your statement. It is not proof. Verify first. Do not copy the checks that a worker reports.
- `done` and `claim` refuse a task while a task that it needs, directly or indirectly, is not `done`.
- `reopen` returns `affected`: the claimed or finished tasks that need this one, directly or indirectly. Examine each of them.
- A blocked slice: add the blocking task, then `dep`, then `release`.
- To release the claim of another owner, make sure that the session is dead. Then use `--force --reason R`.
- Read the Markdown report before you post it. You post it; the script does not call GitHub.

## After a crash

1. Run `list --repo R`. Find the tasks with status `claimed`. `claim_age_s` shows the age.
2. If an open or claimed task has a `result_path`, read that result before you dispatch the slice again.
3. Release each claimed task with `--force --reason R`.

## Storage

The database is `tasks.db` in the lead state directory (`REX_TEAM_STATE_DIR`, default `~/.local/state/rex-team`). The script refuses a location that a worker can write. The Mac lead and the VM lead have separate databases, so use one of them for each repo.

## To move this to its own skill

Move `scripts/tasks.py`, `scripts/tests/test_tasks.py` and this file. Replace `db_path()`, which is the only link to `sandbox.py`, and keep its safety tests. `PRAGMA user_version` controls schema changes.
