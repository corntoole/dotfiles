# Claude Code sandbox policy (lead sessions)

Start lead sessions with `claude-lead`. It:

- checks that the policy parses and that the lead plugin and atelier rules exist,
- refuses flags that would change the policy (`--settings`, `--setting-sources`,
  `--add-dir`, `--permission-mode`, `--dangerously-skip-permissions`,
  `--allowedTools`, `--mcp-config`, `--plugin-dir`, `--agents`, system prompt flags),
- drops `CLAUDE_CONFIG_DIR` and all other variables outside the allowlist, changes
  to the empty `~/lead-work/.lead-cwd`, puts the Rex CLI on PATH, and runs
  `claude --setting-sources user --settings ~/.config/claude/lead-sandbox-settings.json --plugin-dir ~/.config/claude/lead-plugin --append-system-prompt-file <atelier>/AGENTS.md`.

Claude starts with a clean environment. The launcher passes only set variables
on its allowlist and drops secret-looking names even if a prefix allows them.
It reports dropped secret-looking names, not their values, except for two shell
and terminal state variables. In a terminal it then waits for Enter, because
Claude hides the message. If a lead needs another variable, add its exact
name to the allowlist in `claude-lead`. Do not add credentials.

Why:

- `--settings` tier: under strict mode (`allowUnsandboxedCommands: false`) Claude
  Code ignores `excludedCommands` from project settings.
- `--setting-sources user`: a lead can write project files, and project or local
  `additionalDirectories` become sandbox write roots. Only user settings load.
- Empty cwd: the sandbox always lets Bash write the cwd.
- `lead-plugin` gives the rex-team, optmem, retro and writing-for-agents skills
  (links into atelier `.agents/skills`, which the policy write-protects). Start
  one with `/<name>` (or `/lead:<name>`), for example `/rex-team`.
- The atelier `.claude/settings.json` link to the same policy is only a backstop for
  a plain `claude` started in atelier.

## Session memory on krakoa

To use mneme for a lead session, run `claude-lead --optchat`. Put `--optchat`
before `--`. The launcher adds the mneme hooks to the sandbox settings. It does
not change the settings file. If the mneme helper fails, Claude does not start.

`optchatd` can operate without a model server. To start the local model server,
run `~/.local/bin/mneme-model-server`. The first run can download Python packages.
The model files must be in the local cache. The server listens on the socket
`~/.optchat/model.sock`, not on a TCP port: OrbStack makes a port of a virtual
machine visible on the Mac.

The backup runs daily at 12:30. To start it now, run `~/.local/bin/mneme-backup`.
The backup stops `optchatd` if it is active and starts it again after the backup.
The archives go in `~/Backups/optchat`. To restore an archive, use a Python
interpreter that can import `optchat`. Run
`python -m optchat.restore ARCHIVE NEWDIR`. Use a new directory for `NEWDIR`.

## What the policy does

- **Reads:** the Bash sandbox denies reads in `~` by default. Exceptions include
  `~/lead-work`, `~/agent-work`, `~/Projects`, the listed tool and state paths,
  `~/.config/jj`, `~/.gitconfig`, and the lead plugin. `~/.dotfiles` is allowed
  because the Nix link to `lead-plugin` goes through it. Under the three work
  roots, both Bash and the Read tool deny `.env`, `.env.*`, and common credential
  and private key filenames. CA bundles such as `cacert.pem` are not denied by
  these filename rules.
- **Writes:** the cwd, `~/lead-work`, `~/agent-work`, `~/.optmem/memory`,
  `~/.local/state/rex-team`, the temp dirs, and for the dotfiles, skills and atelier
  repos only the jj op/index/object stores and git `objects`, `refs`, `logs`,
  `packed-refs`.
- **Write-protected:** every jj and git config, id, pointer, hook, include,
  `commondir`-type and alternates path of the three repos; under `~/lead-work` and
  `~/agent-work`: every `.git`, `.jj/repo`, `.jj/workspace-config*`,
  `.claude/settings*.json`, `.mcp.json`, `.envrc`, mise file, and the top-level
  `.git`, `.jj`, `.claude`; `~/.optmem/memo`; atelier `AGENTS.md`, `CLAUDE.md`,
  `.agents`, `.claude`, `skills-lock.json`; Claude settings, `~/.config/claude`,
  shell rc files, `~/.local/bin`, and the opt-out log.
- **Network:** `github.com`, `codeload.github.com`, `forge.smol.ai`. github.com is
  still an exfiltration path; the read denies are the real control.
- **Web pages:** `permissions.ask` makes each WebFetch call prompt, also in auto
  mode. Read the address before you approve: it can carry data out. The sandbox
  network list does not limit WebFetch. A fetched page reaches an agent that can
  read the files above, so treat page text as data.
- **Other tools:** `permissions.deny` blocks Read of credential paths and Edit of
  the protected paths. MCP tools are not covered.

## Excluded commands: all are full bypasses

`rex`, the three rex-team launch scripts (`rex_pi.py`, `rex_readiness.py`,
`rex_claude.py`: their `--pi`, `--rex`, `--claude`, `--prompt-file` flags run or
read anything) and `lead-vm` run outside the sandbox. The scripts match only as
`python3 -s -E <path>`, the form that the skill gives. Each call still needs your
approval or the auto-mode classifier. `rex` and the scripts can run any command
in any pane. `lead-vm` only runs commands in the `agent-sandbox` VM as `agent`,
with a working directory under `/work`.

A compound command does not match, so it stays sandboxed. The lead plugin hook
`hooks/rex_alone.py` rejects `rex` and `lead-vm` in that form (pipe, `;`, `&&`,
`$( )`, variable or wrapper, full path) and says to run it alone. It does not
check the launch scripts, and it is not a security control.
Test: `/usr/bin/python3 -B dot_config/claude/tests/test_rex_alone.py`.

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
- `~/.optmem/memory` is writable: memory poisoning persists to later sessions.
- A lead can rewrite your `default@` commit or bookmarks through the shared jj
  store. jj then reports the working copy as stale. Check `jj op log` and
  `jj diff -r @` before `jj workspace update-stale` in dotfiles, skills or atelier.
- Not possible in a lead session: `jj workspace add/forget` (workspace store and
  pointers are denied), `nix eval`/`nix build` (the nix daemon socket is blocked:
  daemon builds could fetch from any host), `jj git fetch/push` over ssh (keys are
  read-denied). Do these as the user or in a `claude-nosandbox` session.
- Host workers (`rex_claude.py`) start with `--setting-sources user` and
  `GIT_CEILING_DIRECTORIES`, because lead workspaces are lead-writable.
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
- `Read(**/x)` matches only under the session cwd. Use a rooted rule such as
  `Read(~/lead-work/**/x)` to cover a work root.
- Skills from `--add-dir` do not load with `--setting-sources user`; plugin skills do.
- A sandboxed command cannot reach the nix daemon socket.
