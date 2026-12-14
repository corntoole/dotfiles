# Bundled team scripts

## Sandbox mode (default)

Pi workers run inside the OrbStack VM `agent-sandbox` as user `agent`. The VM sees only host `~/agent-work/vm` (override: `REX_TEAM_AGENT_WORK`), mounted at `/work`. Commands run through `orb run -m agent-sandbox -u agent -w <vm dir> bash -lc '<cmd>'`, so the login shell supplies `pi` and the proxy env. `scripts/sandbox.py` holds the helpers (`to_vm_path`, `orb_argv`, `sandbox_enabled`).

- `--sandbox` / `--no-sandbox` on `rex_pi.py`, `rex_readiness.py`, and `worker_result.py prepare`. The sandbox is ON unless disabled in one of two ways: `--no-sandbox --reason TEXT`, or env `REX_TEAM_SANDBOX=off|0|false` together with `REX_TEAM_SANDBOX_REASON=TEXT`. `--no-sandbox` without `--reason`, or env off without a reason, is an error (exit `2`).
- Every opt-out prints a stderr warning and appends one JSON line (`time`, `script`, `reason`, `cwd`, `pid`, `details`) to `~/.local/state/rex-team/sandbox-optout.log` (directory `REX_TEAM_STATE_DIR`, created `0700`). If that directory is under the host root the script refuses (exit `2`). `dispatch.json` records `sandbox` and `sandbox_reason`.
- Workspaces and run directories must be under `~/agent-work/vm`; otherwise the scripts refuse. Workers get only VM paths (`/work/...`).
- VM workers never run `jj` or `git`; the lead commits in `~/lead-work`.
- `rex_readiness.py --pi` is an error in sandbox mode.

### Moving code in and out (`scripts/vm_workspace.py`)

```sh
python3 -s -E scripts/vm_workspace.py export  --src ~/lead-work/repo --name slice-a      # copies to ~/agent-work/vm/slice-a
python3 -s -E scripts/vm_workspace.py collect --src ~/lead-work/repo --name slice-a --out ~/lead-work/slice-a.patch
```

- `export` copies only VCS-tracked files (`jj file list`, run in `--src` on the Mac; untracked/ignored files such as `.env` or `node_modules` never go into the VM). If `jj` fails it exits `2`; it never falls back to copying everything. Tracked names outside the allowlist below are listed as `skipped`. Refuses an existing NAME and any tracked symlink/special file; prints JSON with `host` and `vm` paths.
- `collect` writes a unified diff (text files only: added, removed, changed) from the lead checkout to the VM copy. The patch path must be outside the host root (compared case-insensitively). The VM copy is hostile: it is walked and read through directory file descriptors with `O_NOFOLLOW` and an `fstat` identity check, so a directory swapped for a symlink mid-run is rejected instead of followed. Every path component must match `[A-Za-z0-9._@+=,-]+` (no leading `-`, not `.`/`..`, at most 255 characters, whole path at most 1024). `.jj`, `.git`, `__pycache__` in any case or Unicode form, and names that collide case-insensitively (with each other or with a lead path) are rejected too. Rejected entries go in the `rejected` JSON list; lead files under a rejected VM path go in `skipped` (never turned into removal hunks). Limits: 20000 entries, depth 64, 64 MiB of text; over a limit it exits `2` with no patch. Nothing from the VM copy is executed.
- **The lead must read the `rejected` and `skipped` lists in the collect JSON before applying the patch**, then the patch itself.
- Applying is a separate manual lead step: read the patch, then `cd ~/lead-work/repo && patch -p1 --dry-run < ../slice-a.patch && patch -p1 < ../slice-a.patch`. Run tests in the VM (`orb run -m agent-sandbox -u agent -w /work/slice-a ...`), not on the Mac.
- Worker output is untrusted data. Never run code, `jj`, or `git` inside `~/agent-work` on the Mac, and never install this skill under `~/agent-work`.

### VM-lead mode (`REX_TEAM_MODE=vm-lead`)

The lead itself runs in `agent-sandbox` as user `lead` (uid 1001). The VM sets `REX_TEAM_MODE=vm-lead` for that user. Then:

- `rex` talks to the VM Rex login server (`REX_SERVER`). Every worker pane and every `rex run` runs as `agent` in the VM. The lead has no access to the Mac Rex server. The scripts set `REX_AUTOSTART=false` and refuse to run without `REX_SERVER`: an autostarted personal server would run panes as `lead`.
- No `orb`: panes start `/run/current-system/sw/bin/bash -lc '<cmd>'` (Rex `--shell=none` has no `bash` on its PATH). Paths are the same for lead and agent (`/work/...`); the host root defaults to `/work`.
- Session: `--session`/`--anchor` are optional. The scripts create a session labeled `rex-team` and record its id in `~/.local/state/rex-team/team-session-*.json`; they reuse only the recorded id, never a session found by its label (workers can make sessions too).
- Preflight, `pi auth check`, and tests run as agent through `sandbox.vm_run` (`rex run --wait`, output through a log in `/work/.runs`, block closed after). The lead reads the log only through a dir fd with `O_NOFOLLOW`, as a regular file with one link on `/work`; a swapped log gives `[vm_run: log refused ...]`. CLI: `python3 -s -E scripts/vm_run.py [--cwd /work/DIR] -- COMMAND...` prints the output and exits with the command's status. The output is untrusted text.
- `rex_claude.py`: `--result` must be under `/work` and come from `worker_result.py prepare` (sandbox mode); the allow rule names the run-dir copy of `worker_result.py`, because agent cannot read `/home/lead`.
- Judges run as user `judge` (uid 1002), never as agent: `worker_result.py prepare --judge --slice S --workspace /var/lib/rex-review/DIR` (copy the review material there first; agent cannot read it), then `rex_claude.py --judge --result RESULT --workspace DIR ...`. The pane opens through `REX_JUDGE_SERVER`, creates the result dir in `/var/lib/rex-judge`, and runs the root-owned `/opt/claude-code/bin/claude -p --strict-mcp-config` with only Read, Grep, Glob and the publish command (no trust prompt in print mode). The pane starts `bash --noprofile --norc` and loads only `/etc/profile`, and sets `WORKER_RESULT_PATH`: `publish` refuses any other path. As user `judge`, `publish` also refuses any path that is not `/var/lib/rex-judge/judge-NAME/result.md`, with or without the env. Judge panes call `mkdir` and `python3` from `/run/current-system/sw/bin`, so the judge publish command is `/run/current-system/sw/bin/python3 -I <worker_result.py> publish ...`. `--judge` refuses a skill copy under the lead home: run the root-owned copy in `/etc/lead/skills/rex-team`. Managed settings hold the judge publish rule (`allowManagedPermissionRulesOnly` ignores the pane's own `--settings`/`--allowedTools` allow), so `publish` refuses uid 1001: the lead never publishes.
- `--no-sandbox` is refused (`rex_pi.py`, `rex_readiness.py`).
- Lead checkouts are in `/home/lead/repos` (`lead-clone`); `vm_workspace.py export` copies one to `/work/NAME` (staged inside `/work` through fds only: fchmod, rename with dir fds, inode check; a swapped staging dir is an error), `collect` writes the patch to `/home/lead/...` and lists `sensitive` paths (agent config, hooks, skills, Nix, scripts, build files; a folder name alone such as `.claude` counts): read those hunks first. Every symlink and every nested repo (a folder with `.git` or `.jj`) is listed in `sensitive` as `PATH -> TARGET` (the link text, or `gitlink`), whatever its name. Commits leave the VM only as signed bundles (`lead-export`; the user runs `lead-import` on the Mac).
- Run the scripts with `python3 -s -E` (review C10 M1): `-s` skips the user site (`~/.local/lib/python3.*/site-packages`, where a `.pth` file runs code in every `python3`) and `-E` ignores `PYTHON*` variables. Not `-I`: `-I` also drops the script folder from `sys.path`, and the scripts import each other from it. The VM also sets `PYTHONNOUSERSITE=1` for the lead and moves `~/.local/lib` to the quarantine at each start; `-s -E` is the second layer. Only `worker_result.py publish` is standalone (`python3 -I`).

All the scripts (`rex_pi.py`, `rex_readiness.py`, `worker_result.py`, `vm_workspace.py`, plus helpers `sandbox.py`, `rexio.py`) live under this skill's `scripts/` directory. Run them with `python3 -s -E` using their absolute paths (or paths relative to the skill directory).

## 1. Launch a preflighted Pi pane (`scripts/rex_pi.py`)

```sh
python3 -s -E scripts/rex_pi.py \
  --workspace /absolute/path/to/worktree \
  --model anthropic/claude-haiku-5.5 \
  --thinking low \
  --label finder
```

- Uses `REX_SESSION` and `REX_BLOCK` by default (`--session`, `--anchor`, `--split`, `--ratio`, `--label` override them). Preserves current focus and prints Rex JSON output with the new block ID.
- Resolves Pi, Node, and Rex and runs `pi --version` and `node --version` with the exact `PATH` the child will receive. Never installs tools.
- Exits `2` without changing the pane layout if any prerequisite is missing or unusable.
- Launches with `rex split --shell=none`, explicit absolute paths, and required `--model` and `--thinking`.
- Overrides: `--pi`, `--node`, `--rex`, `--orb`.
- **Sandbox mode (default):** requires the workspace under `~/agent-work/vm`. Preflight runs `pi --version && node --version` through `orb` (exit `2`, no layout change, on failure). The pane runs `rex split ... --shell=none -- orb run -m agent-sandbox -u agent -w <workspace_vm> bash -lc 'exec pi --model M --thinking T'`. After the Rex JSON it prints a line `{"sandbox": true, "machine": ..., "workspace_vm": ...}`. `--no-sandbox --reason TEXT` keeps host behavior, warns on stderr (`sandbox OFF for this pane (opt-out)`), and records the opt-out.

## 2. Reset and check Pi readiness (`scripts/rex_readiness.py`)

```sh
python3 -s -E scripts/rex_readiness.py \
  --pane block:... \
  --model anthropic/claude-haiku-5.5 \
  --thinking low \
  --provider openrouter
```

- Checks provider authentication first via `pi auth check --json --no-refresh` (through `orb` in sandbox mode) (never prints credentials). If authentication is not ready, exits `1` before `/new`, preserving the existing session.
- Sends `/new`, restores `--model` and `--thinking`, and polls the pane status line until verified. The status line may render as `provider/model • thinking` or `(provider) model • thinking`; both are accepted.
- Zooms the pane while polling (narrow panes cut the status line) and always un-zooms afterwards; focus is unchanged.
- Send/key/capture go through `rexio.py` (no private copies). `rexio.send_and_submit` can be wrong both ways: Pi echoes the submitted prompt near the bottom, so it may press Enter again on an empty input (harmless); a bordered input box that wraps the tail splits the match text, so it may report "submitted" while the prompt is still in the input. Treat it as best effort and look at the pane when it matters.
- Returns `reset verified`, `settings: verified`, and `capacity: unverified`.
- **Optional synthetic capacity check:** add `--smoke --workspace /absolute/empty/workspace --timeout 30`. Dispatches a synthetic ticket-01 publish prompt with no repo reads or live memory. Distinguishes `ready`, `capacity failed`, `authentication failed`, and `no result yet`. Never retries or upgrades the model tier.

## 3. Worker slice result handoff (`scripts/worker_result.py`)

Works identically for Pi panes and manually started Claude Code panes.

### Prepare (lead)

```sh
python3 -s -E scripts/worker_result.py prepare \
  --slice storage-hardening \
  --workspace /absolute/path/to/worktree \
  --runs-dir /absolute/path/to/runs
```

Creates a private `0700` run directory outside the workspace, writes `dispatch.json`, and prints JSON with a fresh absolute `result_path`. Use a new preparation for every slice. The parent directory is chosen by `--runs-dir`, else `REX_TEAM_RUNS_DIR`, else the system temp directory; `dispatch.json` records the chosen parent as `runs_dir`. (Legacy: `--parent` still works as a direct override.)

**Sandbox mode:** the runs dir must be under `~/agent-work/vm` (default `~/agent-work/vm/.runs`, created if missing). `worker_result.py` is copied into the run directory (it stands alone), and `dispatch.json` plus the printed JSON add `sandbox`, `workspace_vm`, `result_path_vm`, and `publish_script_vm`. Workers publish with `python3 <publish_script_vm> publish --result <result_path_vm> ...`; the lead waits on the host `result_path`.

### Publish (worker)

```sh
python3 -I /absolute/path/to/scripts/worker_result.py publish \
  --result /absolute/private/run/result.md \
  --status "ready for review" \
  --changes "Workspace: /absolute/worktree; changed parser.py only" \
  --checks "python3 -m unittest: 12 tests passed"
```

Host workers run the skill's own protected copy with `python3 -I` (never a copy in a run dir: a lead session can write run dirs, and `-I` stops planted modules beside the script). VM workers use the run-dir copy, because the VM is the boundary.

Opt-out records also go to the macOS unified log (`log show --predicate 'eventMessage CONTAINS "rex-team-optout"' --last 1d`). A sandboxed lead can rewrite the file log, not the unified log.

Use `--status blocked` when work cannot finish. Writes beside the target, `fsync`s, and atomically renames into place.

### Wait (lead)

```sh
python3 -s -E scripts/worker_result.py wait \
  --result /absolute/private/run/result.md \
  --timeout 300
```

Prints one JSON object:

- `ready for review` or `blocked` (exit `0`): complete result at this exact path.
- `no result yet` (exit `1`): deadline expired or file incomplete (not a test verdict).

Ignores results written to any other slice's path.

## 4. Launch a Claude Code worker pane (`scripts/rex_claude.py`)

```sh
python3 -s -E scripts/rex_claude.py \
  --workspace /absolute/path/to/worktree \
  --model claude-sonnet-5-5 \
  --effort medium \
  --label judge \
  --result /absolute/private/run/result.md \
  --prompt-file /absolute/path/to/prompt.md \
  --read-only
```

- Uses `REX_SESSION` and `REX_BLOCK` by default (`--session`, `--anchor` override; `--split` defaults to `right`, `--ratio` to `50`, `--label` required).
- Starts the worker as `/usr/bin/env GIT_CEILING_DIRECTORIES=<workspace parent> claude --setting-sources user ...`. A lead session can write project files in the workspace (`.claude/settings*.json`, `.mcp.json`) and a parent `.git`, so host workers load neither.
- Builds a `--settings` JSON with `permissions.additionalDirectories` set to the directory containing `--result`, and `permissions.allow` containing `Bash(python3 -I <absolute path to worker_result.py> publish:*)`. With `--read-only` (judge workers) it also allows `jj diff/log/show/status` and `git diff/log/show`.
- Resolves `claude` and `rex` on the current `PATH` (`--claude`, `--rex` override); exits `2` with a clear message if either is missing.
- Runs `rex split -s SESSION -b ANCHOR --split S --ratio N --label L --focus=false -c WORKSPACE --json --shell=none -- claude --model M --effort E --settings JSON -- PROMPT`.
- `--dry-run` prints the full argv as JSON and runs nothing.
- After a real launch it prints the Rex JSON and warns on stderr: Claude Code may show a folder trust prompt in this pane; the user must answer it (the lead must not).
- `rex_claude.py` launches host-side lead/judge panes (Claude Code on the Mac, no sandbox) and is exempt from the opt-out log. Use it only for lead and judge work; workers go through `rex_pi.py`.
- VM-lead mode: managed settings set `allowManagedPermissionRulesOnly`, so a Claude worker pane as agent loses its `--settings` allow rules (publish, read-only jj/git) and would ask for each one. Managed settings also pin `PATH`, `JJ_CONFIG`, `GIT_CONFIG_*` for every Claude in the VM. Do not run Claude workers as agent; use Pi workers (`rex_pi.py`). The judge publish rule is the one managed allow rule.

### `collect` rejection kinds

`bad name`, `excluded name`, `case collision`, `case collision with lead`, `symlink`, `special`, `changed during walk`, `type changed`, `untracked lead dir`, `untracked lead file`, and `lead symlink|special|unreadable`. Additions are allowed only in lead directories that hold tracked files, or in directories that do not exist in the lead. Export stages in `.rex-team-staging-*` in the host root's parent (not visible to the VM); a crash can leave one behind, and it is safe to delete.
