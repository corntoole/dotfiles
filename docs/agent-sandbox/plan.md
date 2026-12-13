# Agent sandbox plan

Status: 2026-12-12. Bookmark `feat-sandboxing` in dotfiles, skills and atelier.
All commits are local. Nothing is pushed.

## 1. Goal

Sandbox agentic coding sessions:

- **Workers** (Pi and Claude Code panes started by the rex-team lead) run in an
  isolated VM.
- **The lead** (a Claude Code session on the Mac) runs with the Claude Code
  sandbox.
- The sandbox is on by default. An opt-out is per session, needs a reason, and
  is logged.

## 2. Decisions (from the user)

| Id | Decision |
|---|---|
| A2 | Claude Code / Pi sandbox settings, plus a top-level VM sandbox. |
| A5 | Always on. Opt-out per session. |
| B6 | dotfiles holds the sandbox configs (nix flakes). skills holds the skill source. atelier holds the deployed standing rules. |
| B7 | rex-team launches workers in the sandbox. |
| C11 | Judge thinking: medium; escalate to high when gaps are found. |
| D13 | Write a helper for Claude Code handoffs (`rex_claude.py`). |
| E15 | Lead sandbox: copy the memo executable and memory store. |
| H5 (a) | The lead runs on the Mac. Workers run in the VM. |
| VM | OrbStack isolated NixOS 25.11 machine `agent-sandbox`, own nixpkgs input. |
| Egress | Squid peek-and-splice (no TLS decryption) plus nftables, allowlist. |
| Mount | Narrow: only `~/agent-work/vm` at `/work`. |
| Workers | VM workers only edit files. The lead runs jj on the Mac and runs tests in the VM. |
| D4 | Lead policy file in dotfiles, linked with `mkOutOfStoreSymlink`. Opt-out wrapper `claude-nosandbox`. |
| D4b | The 7 changes after review 1 (see section 5). |
| D4d | Option A (structural fix) after review 3. |

## 3. Threat model

A lead or worker session is steered by prompt injection (worker output,
patches, web pages, repo files). It then tries to:

1. read credentials,
2. send data out,
3. persist code or turn the policy off,
4. run untrusted code outside the sandbox, now or later.

Item 4 "later" is the hard class: a sandboxed command writes a file that a
process **outside** the sandbox (the user, a host worker, a hook) runs or trusts
later, with no prompt.

Accepted by the user: `rex` (and the rex-team launch scripts) is a full bypass.
Each call still needs approval or the auto-mode classifier.

## 4. What is built

### 4.1 VM (dotfiles)

| Commit | Content |
|---|---|
| wmuslnwu | `nixosConfigurations.agent-sandbox`: user `agent` (uid 501), no sudo, locked root, `nix.allowed-users = [root]`. |
| uomymwmp | Own `nixpkgs-sandbox` input (nixos-25.11). |
| mkzkmvns, yszmnxpu | Egress: Squid on 127.0.0.1:3128, SNI peek/splice per allowed host, no-SNI and IP-literal deny, nscd off, nftables uid-501 output chain. |
| ntuvmwoq | `agent-install-tools` (pinned claude-code and pi). |
| nnzstlwq | Host header: narrow mount, build from a copy in `/root/flake`. |

Evidence: VM runtime test `probes/vm-runtime-agent.sh`, 41/41 PASS. Opus PASS
after 3 FAIL rounds (DNS leak, domain fronting, no-SNI, helper overload).

Known limits: ECH, SNI change after TLS 1.3 HelloRetry, exfiltration through
allowed hosts, one VM worker at a time (shared uid and `/work`).

### 4.2 rex-team skill (skills, deployed copy in atelier `.agents/skills/rex-team`)

| Commit | Content |
|---|---|
| mqtmuzkp | runs-dir, readiness fix, `rex_claude.py` launcher. |
| tnsuylvs, qswqupww | Pi workers start in the VM through `orb run`. Readiness accepts the bare model name. |
| sxyvtqoq | Narrow-mount workflow: `vm_workspace.py export/collect` (plain copies, patch exchange, many path checks). Opus PASS. |
| zypoxzsv | Export skips tracked symlinks. |
| sompmolm | jj workspaces need `--no-colocate` (colocated jj 0.48 sets `extensions.relativeworktrees`, which breaks Nix `git+file:` fetches). |
| pyxtvsuo | Host workers publish with `python3 -I`. Opt-outs also go to the unified log. |

Tests: 97, pass in the VM.

### 4.3 Lead policy (dotfiles `dot_config/claude/`, atelier links)

Files: `lead-sandbox-settings.json`, `claude-lead`, `claude-nosandbox`,
`lead-vm`, `README.md`. Home-manager links them to `~/.config/claude/` and
`~/.local/bin/`. atelier `.claude/settings.json` links to the policy.

Current policy (D4d):

- Reads: `~` denied, then an allowlist of work dirs, tool dirs and the lead plugin.
- Writes: the cwd (`~/lead-work/.lead-cwd`), `~/lead-work`, `~/agent-work`,
  `~/.optmem/memory`, `~/.local/state/rex-team`, narrow jj/git store paths of
  dotfiles, skills and atelier.
- Write denies: store configs, ids, pointers, hooks, includes, alternates; every
  `.git`, `.jj/repo`, `.claude/settings*`, `.mcp.json`, `.envrc`, mise file under
  `~/lead-work` and `~/agent-work`; `~/.optmem/memo`; atelier rules, skills and
  `skills-lock.json`; Claude settings, shell rc, `~/.local/bin`, opt-out log.
- Network: `github.com`, `codeload.github.com`, `forge.smol.ai`.
- `excludedCommands`: `rex`, three rex-team scripts (plugin and real paths), `lead-vm`.
- `permissions.deny`: WebFetch, Read of credentials, Edit of protected paths.
- `claude-lead`: `--setting-sources user`, `--settings` tier, `lead` plugin for the
  rex-team skill, atelier `AGENTS.md` appended to the prompt, empty cwd, policy
  parse check, refuses policy-changing flags, unsets `CLAUDE_CONFIG_DIR`.
- `lead-vm`: only `agent-sandbox`, user `agent`, workdir under `/work`, no CMD
  that starts with `-`.
- Host workers (`rex_claude.py`): `--setting-sources user`,
  `GIT_CEILING_DIRECTORIES=<workspace parent>`, publish with `python3 -I`.

Facts found by live testing (Claude Code 2.1.345):

1. Under strict mode, `excludedCommands` from project settings are ignored.
   Only user, managed and `--settings` tiers count.
2. `permissions.deny` `Edit(...)` rules also become sandbox write denies.
3. `**/` globs match only under the session cwd. `~/x/**/` and absolute paths work.
4. Project settings merge with `--settings`.
5. The session cwd is always writable, even when it is not in `allowWrite`.
6. Keychain access through `security` is blocked in the sandbox.
7. Project and local `additionalDirectories` become sandbox write roots (from
   the binary text, review 3). `--setting-sources user` stops this.
8. Skills from `--add-dir` do not load with `--setting-sources user`. Plugin
   skills (`--plugin-dir`, also through a symlink) do.
9. The nix daemon socket is blocked in the sandbox.

Evidence: `probes/lead-policy-probe.sh`.
- D4c: `probes/lead-policy-probe.d4c.out`, 60/60 (cwd atelier, did not model B5).
- D4d: `probes/lead-policy-probe.d4d.out`, 79/79, run with the exact `claude-lead`
  flags and cwd `~/lead-work/.lead-cwd`, from the workspace files (before deploy).
  After deploy, run it once more through the real `claude-lead`.

## 5. Review history (lead policy)

| Round | Judge | Verdict | Main findings | Result |
|---|---|---|---|---|
| D4 | Opus, medium | FAIL | Exclusions ignored in project tier; credential reads open; opt-out log writable; network too wide; only Bash sandboxed. B1 and B2 not real (live test). | D4b |
| D4b | Opus, medium | FAIL | jj workspace-config plant (auto-migrated and trusted); git `branchless/config` include; run-dir `worker_result.py`; script flags are bypasses; cwd writable; mise names. | D4c |
| D4c | Opus, high | FAIL | memo exe, parent `.git`, atelier `commondir`, workspace `.claude` hooks, local `additionalDirectories`. | D4d |
| D4d | Opus, high | FAIL | See section 6b. Report: `~/lead-work/runs/worker-result-pzvuk1t8/result.md`. | Open |

Full reports (local, not in git):
`~/lead-work/runs/worker-result-qprgbsbu/result.md` (D4),
`~/lead-work/runs/worker-result-55p8pub2/result.md` (D4b),
`~/lead-work/runs/worker-result-g1k18h_o/result.md` (D4c).

## 6. Findings of review 3 (D4c) and their status after D4d

| Id | Finding | Status |
|---|---|---|
| B1 | `~/.optmem/memo` (an executable) is in writable `~/.optmem`. The next unsandboxed `memo` call runs a replaced file. | Fixed: only `~/.optmem/memory` writable, `memo` denied. |
| B2 | `~/lead-work/.git` can be planted. Lead workspaces have no `.git`, so git walks up. Host judges (auto-approved `git diff/log/show`) and the shell prompt run its `core.fsmonitor`. Reproduced. | Fixed: all `.git` under `~/lead-work` denied; host workers get `GIT_CEILING_DIRECTORIES`. |
| B3 | atelier `.git/commondir`, `rebase-merge`, `sequencer`, `objects/info/alternates` are writable (atelier is the cwd). Reproduced with `commondir`. | Fixed: atelier not writable; narrow store paths; alternates denied. |
| B4 | `~/lead-work/**/.claude/settings*.json` and `.mcp.json` are writable. Host workers started there run their hooks. Reproduced. | Fixed: denied, and host workers use `--setting-sources user`. |
| B5 | atelier `.claude/settings.local.json` `additionalDirectories` makes `~/Projects/personal/corntoole` a write root in real lead sessions. Not probed. | Fixed: `--setting-sources user`, cwd not atelier; probed (skills, gpas-spec BLOCKED). |
| M1 | D4c skill changes and `claude-lead` are not deployed. | Open (user deploy) |
| M2 | atelier `skills-lock.json` is writable and selects the source of the next skill install. | Fixed: denied. Still diff before reinstall. |
| M3 | The shared jj store lets a lead rewrite the user's `default@` or bookmarks. jj reports "stale" first; no silent checkout. | Documented in README. |
| M4 | `jj workspace add/forget` do not work in a lead session. `nix eval path:` is not probed. ssh remotes fail (keys denied). | Documented; nix daemon blocked on purpose (probed). |
| m1 | `claude-lead` flag filter misses `--allowedTools`, `--mcp-config`, `--plugin-dir`, `--agents`; env `CLAUDE_CONFIG_DIR`. | Fixed. |
| m2 | Rename of an ancestor of a denied path: probe with a fixture only. | **Wrong**: the probe had no denied path under the renamed dir. Review 4 shows renames defeat multi-part denies (6b B2). |
| m4 | Probe method must use the real deployed `claude-lead` (all tiers). | Same flags used; real run after deploy. |

## 6b. Findings of review 4 (D4d)

Key fact (fixture, reproduced): the sandbox blocks a direct write to a
multi-part denied path such as `ws/.jj/repo` or `ws/.claude/settings.json`, but
**renaming or symlinking its parent** (`mv .jj .jj-old; mv .jjnew .jj`,
`ln -s … .claude`) is allowed. Single-name denies (`.git`, `.mcp.json`,
`.envrc`, `mise.toml`) hold. jj walks up to find `.jj` and has no ceiling.

| Id | Finding | Proposed fix |
|---|---|---|
| B1 | Host workers run `worker_result.py` from the dir of the `rex_claude.py` that launched them; from a lead-work copy that file is lead-writable, auto-approved, unsandboxed. | `rex_claude` refuses a `worker_result.py` under a lead-writable root; require the protected atelier path. |
| B2 | `.jj` swap in a lead workspace plants `workspace-config.toml`; jj migrates, trusts and runs it on `jj diff`. Same for `.claude` swap. Reproduced. | Usage rule: the user and host workers never run jj/git with cwd or `-R` under `~/lead-work` or `~/agent-work`; review from the main repo (`jj -R <main> diff -r <ws>@`). Judges start in the run dir; read-only rules pinned to `-R <main repo>`. |
| B3 | A bare repo planted in the workspace root (`HEAD`, `objects`, `refs`, `config` with `core.fsmonitor`) runs on `git status/diff` despite `GIT_CEILING_DIRECTORIES`. Reproduced. | `safe.bareRepository = explicit` in `~/.gitconfig` (home-manager) and in the host-worker env (`GIT_CONFIG_COUNT`). Verified by the judge. |
| M1 | Plain `claude` or `claude-nosandbox` started in a lead workspace loads its (swappable) project settings and hooks. | `claude-nosandbox` passes `--setting-sources user`; document. |
| M2 | User-scope MCP servers (atuin: full shell history and output) load in lead sessions, outside the sandbox. | `claude-lead` adds `--strict-mcp-config`. |
| M3 | `worker_result.py publish --result <any path>` overwrites any file (auto-approved). | Require `result.md` with a matching `dispatch.json` beside it, no symlinked parent. |
| M4 | `dot_config/claude/**` is linked out of store: a lead commit goes live at checkout (plugin hooks/MCP, policy). | Review rule; `claude-lead` refuses extra files in the plugin dir. |
| m1 | Symlinks planted in `~/.optmem/memory` and the rex-team log redirect unsandboxed writers. | `O_NOFOLLOW` in rex-team; document memo. |
| m2 | `.mise.toml` under the work roots is not denied. | Add globs. |
| m3 | Flag filter misses `--plugin-url`, `--chrome`, `--worktree`, others. | Extend. |
| m4 | `claude-lead` follows a symlinked `.lead-cwd`. | Check not a symlink. |
| m5 | tools.md shows relative script paths; exclusions match absolute paths only. | Docs: absolute paths. |
| m6 | Does `.lead-cwd/CLAUDE.md` load under `--setting-sources user`? | Probe after deploy. |

## 7. Options for the next step

### Option A: D4d structural fix (chosen, built)

1. `claude-lead` starts in an empty `~/lead-work/.lead-cwd` with
   `--setting-sources user`. atelier leaves `allowWrite` and gets the same
   narrow store allowlist as dotfiles and skills. Closes B3, B5, and the cwd
   class. First test whether the rex-team skill and atelier rules still load.
   If not, install them as user-level skills and instructions with home-manager.
2. Writes only to working-copy files: allow `~/lead-work/<ws>` and
   `~/.optmem/memory`. Deny every `.git`, `.jj/repo`, `.claude/settings*`,
   `.mcp.json` and mise file under `~/lead-work` and `~/agent-work`, and
   `~/lead-work/.git`. Deny `~/.optmem/memo` and `skills-lock.json`. Closes B1,
   B2, B4, M2.
3. `rex_claude.py` starts host workers with `--setting-sources user`, and host
   workers get `GIT_CEILING_DIRECTORIES=$HOME/lead-work`. Closes B4 and B2 at the
   consumer side.
4. Extend the `claude-lead` flag filter (m1).
5. Document M3 and M4 in the README.
6. Deploy, then run the probes through the real `claude-lead` (all tiers), add
   the B1–B5 probes, then Opus review at effort high.

### Option B: stop and deploy D4c

Document all open findings as known limits. The sandbox then blocks accidents
and simple scripts, not a steered lead that plants files on purpose.

### Option C: lead in a VM (chosen after review 4; design in section 10)

Run the lead in its own VM (H5 option b, declined before). Removes the
"plant now, run later on the host" class. Needs Rex, memo and jj access from
the VM, and a new review.

## 8. Deploy steps (user)

1. dotfiles: bring `feat-sandboxing` into the build branch, then `bin/nix-switch`.
2. atelier: rebase the working copy onto `feat-sandboxing`.
3. Reinstall rex-team in atelier only after a diff of the source against the
   reviewed copy (M2).
4. Start new lead sessions with `claude-lead`. Start the skill with `/rex-team`
   (or `/lead:rex-team`).
5. Run `probes/lead-policy-probe.sh` once through the real `claude-lead`.

## 9. Probe cleanup

Attack probes create empty files. Remove them from outside the sandbox before
any jj or git command runs in that repo:

- `<repo>/.jj/workspace-config.toml` for each repo and lead workspace
- `<run dir>/json.py`
- `atelier/notes/{.env.sbx,mise.local.toml,.tool-versions}`
- `~/lead-work/sbxm`, `~/lead-work/sbx-fx`, `~/lead-work/sbxsub2`, `~/lead-work/dotfiles-sandbox/sbxsub`, `~/agent-work/vm/sbxp-export`
- `atelier/.git/objects/info/alternates` (empty file) if a probe made it
- `~/lead-work/.claude` if a session ever ran with cwd `~/lead-work`
- empty `sbxprobe` jj commits: `jj abandon 'description(exact:"sbxprobe\n") & empty()'`

## 10. Option C design: lead in a VM (draft, needs user decisions)

### 10.1 Facts found

- `rex` talks to the Rex server through the Unix socket in `REX_SERVER`
  (`~/Library/Application Support/rex/server.sock`). The `rex` binary is
  Mach-O arm64. A Linux VM cannot run it, and an isolated VM cannot reach the
  socket.
- Raw Rex access is host code execution (`rex run`, `rex do` with Lua,
  `rex send` to any pane, `rex api`). So a VM lead with raw Rex access is not
  sandboxed. Rex access must go through a host broker with fixed operations.
- `memo` is one Python script plus `~/.optmem/memory`.
- `agent-sandbox` egress already allows `api.anthropic.com`.

### 10.2 Proposed design

1. **VM.** New OrbStack isolated machine `lead-sandbox` (NixOS 25.11,
   `nixpkgs-sandbox`, Squid egress like `agent-sandbox`). Separate from
   `agent-sandbox`, so workers cannot write lead state.
2. **Mounts.** `~/agent-work/vm` at `/work` (patch export/collect, as today;
   still untrusted), `~/lead-vm/rpc` at `/rpc` (broker queue),
   `~/lead-vm/outbox` at `/outbox` and `~/lead-vm/inbox` at `/inbox`
   (git bundles). No other host path.
3. **Repos.** The lead keeps its own jj clones on the VM disk, seeded from git
   bundles that the host writes to `inbox`. The lead commits there.
   `lead-export` writes bundles to `outbox`. The user runs `lead-import` on the
   Mac: `git bundle verify`, then fetch into `refs/remotes/lead/*` only. jj
   shows `feat-sandboxing@lead`. No host process runs code or reads config
   from a VM-written repo.
4. **Rex broker.** Host daemon `rex-broker` (`/usr/bin/python3 -I`, launchd
   agent from home-manager) reads JSON requests from `~/lead-vm/rpc`, checks a
   fixed schema, and runs fixed `rex` commands. Operations: `launch` (a fixed
   preset: Pi worker or Claude judge, always `orb run -m agent-sandbox -u agent
   -w /work/...`), `send` and `send-key` (enter, escape, ctrl-c) to panes that
   the broker made, `capture` of those panes, `close`, and `vm-run` (argv in
   `agent-sandbox`, with the `lead-vm` argument checks). No `run`, `do`, `api`,
   or other panes. This replaces "rex is a full bypass" (section 3).
5. **Judges.** Claude judges run in `agent-sandbox` (needs a Claude login
   there) and read a diff file that the lead exports. No host judges.
6. **Tests.** Worker code is tested in `agent-sandbox` through broker `vm-run`,
   never in `lead-sandbox`.
7. **Policy.** Claude Code managed settings in `/etc/claude-code/` inside the
   VM (root-owned, from the flake): sandbox on, deny list, atelier rules as
   managed CLAUDE.md, rex-team skill read-only. The lead cannot change them.
8. **Egress of lead-sandbox.** `api.anthropic.com` and the Claude login hosts
   only. No git hosts (bundles only).
9. **memo.** Per E15: the VM gets a copy of the memo script and its own store,
   seeded from `~/.optmem/memory`. No host process reads the VM store.
10. **Host D4d.** Keep it as a fallback for host sessions. No D4e.
11. **Login.** The user runs `claude` login in each VM. The lead does not
    answer login or trust prompts.

### 10.3 Slices

| Id | Repo | Content |
|---|---|---|
| C1 | dotfiles | `nixosConfigurations.lead-sandbox`: user, egress, tools, managed settings, memo, rules and skill. |
| C2 | skills | `rex-broker` (host) and `rexq` client (VM), schema, tests. |
| C3 | dotfiles | `lead-seed`, `lead-export`, `lead-import` (bundles). |
| C4 | skills | rex-team "VM lead" mode: `rexq` instead of `rex`, result files under `/work/runs`. |
| C5 | dotfiles | Probes (broker refusals, mounts, egress, bundle import), then Opus review at effort high. |
