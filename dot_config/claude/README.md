# Claude Code sandbox policy (lead sessions)

Start lead sessions with `claude-lead`. It checks that the policy parses, refuses
flags that would change it (`--settings`, `--setting-sources`, `--add-dir`,
`--permission-mode`, `--dangerously-skip-permissions`), changes to the atelier
repo, puts the Rex CLI on PATH, and runs
`claude --settings ~/.config/claude/lead-sandbox-settings.json`.

Why the `--settings` tier: under strict mode (`allowUnsandboxedCommands: false`)
Claude Code ignores `excludedCommands` from project settings. The atelier
`.claude/settings.json` symlink to the same file is only a backstop.

Why the fixed cwd: the sandbox always lets Bash write the session cwd. The policy
denies the sensitive paths in atelier; it cannot do that for an unknown cwd.

## What the policy does

- **Reads:** all of `~` is denied, then these are allowed again: `~/lead-work`,
  `~/agent-work`, `~/Projects`, `~/.optmem`, `~/.local/state/rex-team`, tool dirs
  on PATH, `~/.config/jj`, `~/.gitconfig`, `~/.cache/nix`, and Claude's shell
  snapshot dirs. `.env` files under the work roots stay denied.
- **Writes:** the cwd (atelier), `~/lead-work`, `~/agent-work`, `~/.optmem`,
  `~/.local/state/rex-team`, the temp dirs, and for the dotfiles and skills
  repos only the jj op/index/object stores and git `objects`, `refs`, `logs`,
  `packed-refs`.
- **Write-protected:** every jj and git config, id, pointer, hook and include
  file of the three repos (`.jj/workspace-config.*`, `.jj/repo/config*`,
  `store/git_target`, `.git/config`, `hooks`, `info`, `branchless`, `glab-cli`,
  ...), `.jj/repo` pointers and `.git` in `~/lead-work` workspaces, all mise
  file names, `.envrc` and `.mcp.json` under the writable roots, atelier
  `AGENTS.md`, `CLAUDE.md`, `.agents`, `.claude`, Claude settings, shell rc files,
  `~/.local/bin`, and the opt-out log.
- **Network:** `github.com`, `codeload.github.com`, `forge.smol.ai`. github.com is
  still an exfiltration path; the read denies are the real control.
- **Other tools:** `permissions.deny` blocks WebFetch, Read of credential paths,
  and Edit of the protected paths. MCP tools are not covered.

## Excluded commands: all are full bypasses

`rex`, the three rex-team launch scripts (`rex_pi.py`, `rex_readiness.py`,
`rex_claude.py`: their `--pi`, `--rex`, `--claude`, `--prompt-file` flags run or
read anything) and `lead-vm` run outside the sandbox. Each call still needs your
approval or the auto-mode classifier. `rex` and the scripts can run any command
in any pane. `lead-vm` only runs commands in the `agent-sandbox` VM as `agent`,
with a working directory under `/work`.

VM rebuilds need root in the VM, so a lead session cannot do them. Use
`claude-nosandbox`.

## Opt-out

    claude-nosandbox --reason "why" [claude args...]

Needs a non-empty reason. Writes one JSON line (with parent process, tty and Rex
block) to `~/.local/state/claude-optout/sandbox-optout.log`, which lead sessions
cannot write, and to the unified log:

    log show --predicate 'eventMessage CONTAINS "claude-nosandbox"' --last 1d

rex-team `--no-sandbox` opt-outs go to `~/.local/state/rex-team/sandbox-optout.log`
(a lead session can rewrite it) and to the unified log under `rex-team-optout`
(it cannot).

## Known limits

- The four excluded commands are full bypasses (see above).
- github.com allows exfiltration of anything a lead session can read.
- `~/.optmem` is writable: memory poisoning persists to later sessions.
- Run dirs in `~/lead-work/runs` are lead-writable. Host workers must run the
  skill's protected `worker_result.py` with `python3 -I`, never a run-dir copy,
  and treat briefs there as lead-controlled.
- The dotfiles `Edit(...)` rules list today's top-level entries; regenerate them
  when a top-level entry is added.

## Notes from live testing (Claude Code 2.1.345)

- `permissions.deny` `Edit(...)` rules also become sandbox write denies, so the
  dotfiles Edit rules leave out `.jj` and `.git` (the lead's jj commits write there).
- Project settings merge with `--settings`; a stale atelier symlink target adds its
  own denies.
- `**/` globs match only under the session cwd; use absolute paths or `~/x/**/`.
