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

## 10. Option C design: lead in a VM

### 10.1 Facts (spike C0, 2026-12-12, in `agent-sandbox`, cleaned up)

- Rex has Linux builds. Flake `https://pkgs.superlogical.com/rex/nix/stable.tar.gz`
  gives `packages.aarch64-linux.rex` (1.0.1), `nixosModules.default`
  (`services.rex`, `services.rex.loginServer`) and `homeManagerModules.default`.
  One binary is client and server. (The first draft said a Linux VM cannot run
  Rex. That was wrong.)
- A Rex connection can do anything its server account can. No read-only mode,
  no per-session scope. So the lead must never reach the **Mac** Rex server
  (`REX_SERVER` Unix socket). A Rex server **inside** the VM is safe: its panes
  run in the VM.
- C0-1 PASS: the Rex server runs in the OrbStack isolated NixOS container.
- C0-2 PASS: `rex login-server --pam=false` with accounts
  `{"agent":{"principals":["peer:1500"]}}` and an extra Unix listener owned by
  user `lead` (uid 1500): `lead` gets "acting as agent", panes run as uid 501,
  and `agent` cannot read `/home/lead` (mode 700). The login server refuses a
  locked account: `agent` needs password `*` (no login), not `!`.
- C0-3 PASS: the virtiofs `/work` mount shows files as owned by the caller.
  `lead` and `agent` can both read and write it.
- C0-4 PASS: the Mac `rex` 0.1.0-preview.25 (api 24) lists and queries the VM
  server 1.0.1 (api 31) over OrbStack SSH (`-S ssh://<alias>/<socket>`, alias
  for `lead@agent-sandbox` on `127.0.0.1:32222` with the OrbStack ProxyCommand).
  OrbStack SSH forwarding reaches the socket as uid 0, so the policy needs
  `peer:0` -> `agent` for the user's view. The Mac Rex app needs the same
  alias in `~/.ssh/config` (the OrbStack `Include` is not there now).
- `mac` (macctl) in the isolated VM fails ("dial: no such file").

### 10.2 Design (revised after C0)

1. **One VM, two users.** `agent-sandbox` keeps user `agent` (uid 501,
   workers, judges, tests, egress chain). New user `lead` (uid >= 1000, home
   700): Claude, memo, jj clones. Own nftables egress chain for `lead`:
   `api.anthropic.com` and Claude login hosts only.
2. **Rex in the VM.** `services.rex.loginServer` with `pam = false`. Accounts:
   `agent` <- `peer:<lead uid>`, `peer:0`. No account for `lead` or `root`.
   `agent` gets `hashedPassword = "*"`. The lead uses normal `rex` against the
   login server socket. All panes run as `agent` in the VM. The Mac Rex server
   is not reachable. No host broker.
3. **User view.** Mac Rex app "Add Remote Host" with an SSH alias for the VM.
4. **Repos.** `lead` keeps jj clones in its home, seeded from git bundles.
   `lead-export` writes bundles; the user runs `lead-import` on the Mac
   (`git bundle verify`, fetch into `refs/remotes/lead/*` only). Any extra
   virtiofs mount is writable by both uids, so the transfer path is open
   (see 10.4).
5. **Policy.** Claude Code managed settings in `/etc/claude-code/` (root, from
   the flake): sandbox on, deny list, atelier rules as managed CLAUDE.md,
   rex-team skill read-only.
6. **Judges and tests** run as `agent` (Claude login for `agent`).
7. **memo.** Copy of the script and its own store in `/home/lead` (E15).
8. **Host D4d** stays as a fallback for Mac sessions. No D4e.
9. **Login.** The user logs in to Claude as `lead` and as `agent`.

### 10.3 Slices

| Id | Repo | Content |
|---|---|---|
| C1 | dotfiles | `agent-sandbox`: user `lead`, Rex input and login server, lead egress chain, managed settings, memo. |
| C2 | dotfiles | `lead-seed`, `lead-export`, `lead-import` (bundles); SSH alias for the Rex app. |
| C3 | skills | rex-team "VM lead" mode: login-server socket, `/work` paths, no `orb run` (already in the VM). |
| C4 | dotfiles | Probes (lead cannot reach Mac Rex, egress, `agent` cannot read lead home, bundle import), then Opus review at effort high. |

### 10.4 Open points

- Bundle transfer: every virtiofs mount is writable by both uids. Options: the
  lead signs bundles (key in `/home/lead`) and `lead-import` checks the
  signature, or the Mac pulls with `orb run -u lead cat` into a Mac-only dir.
- A worker (`agent`) can drive every `agent` pane, judges included. Same as
  today.
- Mac client api 24 vs server api 31 worked for `ls` and `whoami`; check the GUI.

### 10.5 C1 (built 2026-12-13, probes pass)

Files: `flake.nix` (input `rex`, follows `nixpkgs-sandbox`; module on
`agent-sandbox`), `hosts/agent-sandbox/lead.nix` (new), `egress.nix`,
`configuration.nix`, `agent-tools.nix`.

- `lead` uid 1001, home 0700, password `!`. `agent` password `*`.
- `services.rex.loginServer` (pam off): `agent` <- `peer:1001`, `peer:0`.
  Extra socket `/run/rex-lead/lead.sock`, chowned to `lead` by ExecStartPost
  (directory root 0755). Lead env: `REX_SERVER` to that socket, Mac `REX_*`
  unset.
- Egress: squid port 3128 = agent hosts, 3129 = lead hosts
  (`api.anthropic.com`, `claude.ai`, `platform.claude.com`,
  `console.anthropic.com`, `registry.npmjs.org`). nftables: each uid only its
  own port; the other port is dropped. Access log format `audit` with `lp=`.
- Audit: journald `Storage=persistent`.
- Managed settings: only `disableBypassPermissionsMode = disable`. The VM is
  the sandbox. Claude bubblewrap in the container is untested.
- Login hosts are a guess; the C1 probe confirms them.

Build steps (needs `orb *` excluded at the user tier, decision A): push a
copy to `/root/flake`, `nix flake lock` as root in the VM (new `rex` input),
pull `flake.lock` back, `nixos-rebuild switch --flake /root/flake#agent-sandbox`,
then probes: lead socket owner, `rex whoami` as lead = agent, pane uid 501,
agent cannot open `/home/lead` or `lead.sock`, lead egress (allowed and
refused hosts, port 3128 refused), agent cannot use 3129, journald
persistent, squid `lp=`.

C1 results (2026-12-13). Flake copied via `/work`, checked by SHA-256 of all
148 files in `/root/flake`, `rex` locked to 1.0.1, built (squid parse check
passes), switched.

| Probe | Result |
|---|---|
| `/run/rex-lead/lead.sock` | `lead:root 0600`, directory `root 0755` |
| lead `rex whoami` | uid 1001 via login-server, acting as agent |
| lead pane uid | 501 |
| lead writes `/run/rex-lead` | denied |
| lead `mac id` | fails (no socket) |
| agent reads `/home/lead` | denied |
| agent opens `lead.sock`, `login-server.sock` | EACCES |
| lead 3129: api.anthropic.com, claude.ai, platform.claude.com, console.anthropic.com | tunnel (404, 403 from site, 200, 301) |
| lead 3129: github.com, example.com | squid TCP_DENIED (curl 60) |
| lead via 3128, lead direct 1.1.1.1 | dropped (timeout) |
| agent 3128: github.com | 200; claude.ai: TCP_DENIED |
| agent via 3129, agent direct | dropped (timeout) |
| journald | persistent; login-server logs uid, account, status |
| squid access.log | `lp=3128` / `lp=3129` per line, TCP_DENIED visible |

Notes: socket-level refusals (EACCES) are not in the Rex log; only
connections that reach the login server are. The spike user's stale
`/run/user/1500` mount caused a dbus warning on switch; removed.

### 10.6 C2: signed transfer (built 2026-12-13, tests pass)

Files: `hosts/agent-sandbox/lead-transfer.nix` (VM wrappers, uid 1001 only),
`hosts/agent-sandbox/lead-transfer/` (`lead_export.py`, `lead_clone.py` for
the VM; `lead_import.py`, `lead_seed.py` for the Mac;
`test_lead_transfer.py`), `home.nix` links `~/.local/bin/lead-import` and
`lead-seed`.

Flow:
1. One time, in the VM as lead: `lead-keygen` (ed25519 key in
   `/home/lead/.ssh`, jj signing config, prints the allowed_signers line).
   The user puts the line in `~/.config/lead-import/allowed_signers` on the Mac.
2. Seed (Mac): `lead-seed REPO` writes `.lead-inbox/REPO-<time>.bundle` and
   prints its sha256. VM: `lead-clone NAME SHA256` refuses other bytes.
3. Export (VM): `lead-export REPO DIR BOOKMARK...` writes bundle, manifest
   (repo, seq, refs, bundle sha256) and manifest signature (namespace
   `lead-bundle`) with O_EXCL | O_NOFOLLOW through a directory fd.
4. Import (Mac): `lead-import REPO-SEQ` copies to a private dir, checks the
   signature, seq (no replay), bundle sha256, `git bundle verify`, fetches the
   signed refs only (fsck, hooks off) into `refs/lead-incoming/*`, checks the
   tips, requires `%G? == G` on every new commit, then moves them to
   `refs/remotes/lead/*` (jj: `BOOKMARK@lead`). `--dry-run` moves nothing.

Audit: Mac `~/.local/state/lead-import/import.log` (JSON line per seed and
per import, accepted or refused, with key fingerprint) plus `logger -t
lead-import`; VM journald `lead-export` entries with `_UID`.

Evidence: 19/19 tests in the VM (as agent) and 19/19 on the Mac (macOS
ssh-keygen, git 2.x): happy path, replay, tampered bundle, swapped bundle,
tampered manifest, wrong key, unsigned commit, renamed manifest, unknown repo,
bad names, symlinked outbox, symlinked file, FIFO, dry run, export O_EXCL,
export symlinked outbox, bad bookmark, seq order, seed+clone, clone with wrong
sha256. End to end: real `lead` key, jj 0.35 signed commit (`sig=good`),
`lead-export`, Mac import into a scratch repo: accepted, Mac git `%G?` = G;
journald entry with `_UID` 1001.

Limits: a signature shows that the lead made the commit, not that the
content is safe; the user still reviews the diff. A worker can delete or
corrupt outbox files (import refuses; denial of service only).

### 10.7 C3: rex-team VM-lead mode (built 2026-12-13, tests pass)

skills `rex-team/scripts`: `sandbox.py` (`vm_lead()`, `worker_argv`,
`team_session`, `vm_run`, `first_json`, `VM_BASH`; `to_vm_path` is the
identity in vm-lead mode), `rex_pi.py`, `rex_readiness.py`, `rex_claude.py`
(vm-lead branches; `--no-sandbox` refused), new `vm_run.py`, tests
`test_s1f.py`; docs `SKILL.md`, `references/tools.md`. dotfiles `lead.nix`
sets `REX_TEAM_MODE=vm-lead` for lead.

Live facts: `rex ... --shell=none` resolves the program in the Rex service
PATH (no bash on NixOS), so panes use `/run/current-system/sw/bin/bash -lc`.
`rex run --json` prints indented JSON. On the `/work` virtiofs mount, mode
bits do not separate lead and agent (each sees itself as owner).

Evidence: 114/114 tests in the VM (as agent). Live as lead (scripts copied
to `/home/lead`, hash checked): `vm_run.py -- id -u` = 501, exit codes pass
through, `pi auth check` as agent = ready, vm-run blocks closed; `rex_pi.py`
opened a Pi pane in session `rex-team` running as agent with the right model
and thinking; `rex_claude.py --dry-run` gives a bash -lc pane, user settings
only, allow rule on the run-dir `worker_result.py`. Test session and files
removed.

### 10.8 C4 part 1: VM lead setup and probes (2026-12-13)

Setup: `/etc/lead/CLAUDE.md` (from `hosts/agent-sandbox/lead-CLAUDE.md`,
root-owned), linked from `/home/lead/.claude/CLAUDE.md`. Main repos: `jj git
export --ignore-working-copy` (git refs were stale). The user ran `lead-seed`
for dotfiles, skills, atelier; the lead ran `lead-clone` with each sha256 and
`jj new feat-sandboxing` (tips b744436b6cca, 46c1223817d9, 5d844c6c018d, same
as the Mac). `~/.claude/skills/rex-team` links to `~/repos/skills/rex-team`.
memo copy (E15): pending (user, through `orb run` stdin, not `/work`).

Probes: `probes/vm-lead-probe.sh`, as lead 35/35, as agent 22/22. Two probe
facts: the guest `orb`/`mac` (macctl) exits 0 when it cannot connect, so the
probe checks its output; pure `nix eval` needs no store, so the probe uses
`nix store info` (refused).

### 10.9 Review C4 (Opus, effort high, as agent in the VM): FAIL

Report: `reviews/c4-opus-high.md`. The VM boundary holds (login server,
sockets, per-uid egress, import crypto: "checked and OK").

| Id | Finding | Lead check |
|---|---|---|
| B1 | Lead commits go live on the Mac at checkout: `lead-import`, `lead-seed`, nvim, claude launchers are `mkOutOfStoreSymlink` into the main dotfiles checkout. A lead commit can change the verifier itself. | Real (6b M4, now including the trust anchor). |
| M1 | `vm_run` opens the `/work` log with plain `open`: agent swaps it for a symlink to `~/.ssh/lead_signing`, the lead reads its key. With the key, agent forges outbox files. | Real. |
| M2 | Judges share uid 501 with workers: forged verdicts, and Pi workers can read agent's Claude OAuth token (github egress). | Real. |
| M3 | Everything the lead runs is lead-writable; skill link to `~/repos/skills` runs applied worker patches as lead. 10.2(5) not built. | Real. |
| M4 | `vm_workspace export` stages in `/` in vm-lead mode: fails. | Confirmed (line 438). |
| M5 | The lead's egress is the agent's egress (vm_run, panes). npm is an exfil channel. | Real: document. |
| M6 | Shared `/tmp`: agent could pre-create `/tmp/claude-1001`. | Partly: dirs are per uid, 0700; risk only if agent wins the race. |
| m1-m9 | seed has all branches and stays in `/work`; `update-ref` failure path; `lead-export` accepts any dir; decoy `rex-team` session; rex autostart; OSC 52; shared group; `/proc` cmdline; plan limits. Probe gaps: host gateway, IPv6, listeners, `run0`/`machinectl`, real launch env. | To fix in C5. |

### 10.10 C5 design (user accepted recommendations 1-5, 2026-12-13)

Measured first: a Rex client cannot name an account over a Unix socket
("local users use sudo to request another account"), so `judge` needs a
second login-server instance. m5 is real: with `REX_SERVER` unset, the lead's
`rex` autostarts a personal server as uid 1001 (panes would run as lead).
Seed bundles removed from `/work/.lead-inbox`.

| Slice | Content | Findings |
|---|---|---|
| C5a transfer | No transfer files in `/work`. `lead-seed REPO BOOKMARK...` pipes a named-branch bundle into `orb run -u lead lead-clone --stdin` (or `--fetch` into `refs/remotes/mac/*` of an existing clone). Outbox `/home/lead/.lead-outbox` (0700); `lead-import` reads it with `orb run -u lead cat`. `lead-export` only for `~/repos/*`. Atomic `update-ref --stdin`; refusal on failure. `lead-import` lists touched sensitive paths. Mac tools installed from the store (`home.packages`), not out-of-store links. Rule: review lead commits only in a separate jj workspace. | B1, M1 (swap), m1, m2, m3 |
| C5b signer | System user `lead-signer` holds the key (`/var/lib/lead-signer`). Socket-activated signer, socket group `lead-sign` (only lead), SO_PEERCRED check, namespaces `git` and `lead-bundle` only, size limit, journald line per signature. `lead-ssh-keygen` acts as `ssh-keygen -Y sign` for jj and lead-export, and passes other operations to ssh-keygen. New key; old `~/.ssh/lead_signing` deleted; user replaces the Mac allowed_signers line. | M1 (key) |
| C5c judge | User `judge` (uid 1002, own group). Second login server (`/run/rex-judge`), socket `/run/rex-judge-lead/judge.sock` for lead only, peer:1001 -> judge. Egress port 3130, Claude hosts only. Review input `/var/lib/rex-review` (lead writes, judge reads); results `/var/lib/rex-judge` (judge writes, lead reads). agent logged out of Claude; the three Claude login hosts leave `agentHosts`. | M2 |
| C5d lead config | Rules at `/etc/claude-code/CLAUDE.md` (managed, role-scoped). rex-team skill vendored in dotfiles, installed root-owned at `/etc/lead/skills/rex-team`. Managed settings: `allowManagedHooksOnly`, Edit denies for `~/.claude`, `~/.ssh`, `~/.config/jj`, shell rc files, Read deny for Claude credentials. Lead group `lead`, `TMPDIR=/home/lead/.tmp`, `lead-claude` start wrapper. | M3, M6, m7 |
| C5e rex-team | vm-lead: `--autostart=false` on every rex call, team session id kept in lead state, `vm_run` output in a hardened `/work` log read (O_NOFOLLOW, regular file, one link, same filesystem, 1 MiB; not a pipe, review C5 m10), export staging in `/work`, judge route through the judge socket, `collect` lists sensitive paths. | M1 (read), M4, m4, m5 |
| C5f | Probes for all of the above plus review probe gaps; limits written (M5); Opus review. | M5, m6, m8, m9 |

### 10.11 C5 results (2026-12-13)

Built and switched from `/root/flake` (module digest checked). One fix on the
way: `lead-signer-keygen` ordered before the socket made a cycle with
`basic.target` (sockets.target); the signer instances now require it instead.

| Check | Result |
|---|---|
| Transfer tests (VM, as agent) | 30/30: sources (orb/dir), atomic refs, sensitive paths, export only from `~/repos`, seed named branches, clone `--stdin`/`--fetch`, signer (uid, namespace, log fields), client (`-q -Y sign`). |
| rex-team tests (VM, as agent) | 130/130 (16 new: autostart, recorded session, decoy label, log symlink/FIFO/hard link, symlinked `.runs`, export staging with read-only parent, judge prepare/pane/refusals, sensitive paths, symlinked result). |
| Signer live | jj commit `sig=good`, git `%G?`=G; lead cannot read `/var/lib/lead-signer/key`; journal line per request (uid, namespace, sha256, tree, subject). New key `SHA256:FCkTj0fnE/3lxLcJShK/ZDJaF7lYRRGTPvPP7Hlft6Y`; old `~/.ssh/lead_signing` deleted. |
| Export live | `atelier-2` in `~/.lead-outbox` (0700); export from `/work` refused. (Seq 1 was used by a failed try; gaps are harmless.) |
| Probes | lead 62/62, judge 41/41, agent 44/45 (open: agent Claude logout, user step). New: judge socket acts as judge, no rex autostart, signer refuses other uids/namespaces, review/result dir rights, port 3130 per uid, IPv6, host gateway (direct and via squid: 403), run0/pkexec/machinectl, SSH_AUTH_SOCK, listener inventory. |

Limits (review C4 M5, m6, m8, m9), kept on purpose:
- The lead's egress is the agent's egress: whatever the lead runs as agent
  (`vm_run`, panes) can reach GitHub. Do not put secrets or private repos in
  `/work`. Narrowing the agent hosts is the only real control.
- A steered lead can still ask the signer to sign anything. The signer limits
  this to the lead uid and two namespaces and logs each request; it stops key
  theft, not misuse. The Mac review (separate jj workspace, `sensitive` list)
  stays the gate.
- Managed Edit denies do not cover Bash. In default mode each Bash command
  needs the user's approval; in auto mode it may not (review C5 M2).
- Judges read untrusted review material and can be steered to a wrong verdict.
  (C5 M1: judge publish could write any judge path. Fixed in C6, 10.14.)
- agent can read `/proc/PID/cmdline` of lead and judge (no `hidepid` in the
  container). Do not put secrets in argv.
- Mac Rex app and OSC 52/OSC 8 from agent panes: not tested (m6).
- Judge panes live in the judge Rex server; the Mac app shows them only when
  attached to `/run/rex-judge/login-server.sock` (peer:0 maps to judge).
- 10.2(5) is now built: managed `/etc/claude-code/CLAUDE.md`, root-owned skill
  files (the link and the `claude` binary were lead-writable until C6, 10.14).

### 10.12 Later (backlog)

- **Pi-host judges** (user request, 2026-12-13). Today judges run only as
  Claude Code (`rex_claude.py --judge`). The rex-team roster wants
  cross-family judges (`google/gemini-3.7-flash`, `google/gemini-4-carbon`)
  through Pi. Needed: a `rex_pi.py --judge` route (judge Rex server, review
  and result dirs, read-only tools, publish only), Pi login as `judge`, and
  the Pi provider hosts (`radius.pi.dev`, `radius.earendil.com`, maybe
  `openrouter.ai`) in `judgeHosts`. The hosts are an egress allowlist
  addition: ask the user first.
- **Judge pane keeps its output** (user request, 2026-12-13). The first C5
  judge run stopped at the usage limit; its `rex split` pane closed on exit
  and left no trace of why. Fix in `rex_claude.py --judge`: write Claude's
  output to a log in the result dir (only `judge` writes there, the lead
  reads it), or keep the pane open after exit (`--keep-open`). Needs a skills
  commit, a new vendored copy in `lead-skills/`, and a VM rebuild.
- Judge tool updates: `registry.npmjs.org` is not in `judgeHosts`. Add it
  for one `agent-install-tools` run only (user approval), then remove it (done
  this way once, 2026-12-13, option A).

### 10.13 Review C5 (Opus, effort high, as judge): FAIL

Report: `reviews/c5-opus-high.md`. Judge run as `judge` (uid 1002) through
`rex_claude.py --judge` from `/etc/lead/skills`, on dotfiles 38555b39f7e8
(diff from 859ff465ee75) and skills ce5b17aa8e00 (diff from 757a8e8a598f).
The first judge run stopped at the user's usage limit with no result; the
second run (new result path) finished.

C4 re-check: FIXED M1 (as scoped), M4, m1, m2, m3, m4, m5 (skill), m7, m9.
PARTLY FIXED B1 (out-of-store links stay; sensitive list has gaps), M2 (agent
still logged in; `api.anthropic.com` in agentHosts), M3, M6 (judge has no
TMPDIR), probe gaps. ACCEPTED LIMIT M5 (larger than written), m6, m8.

| Id | Finding | Lead check |
|---|---|---|
| B1 | vm-lead `export` stages in `/work`, then `os.chmod(staging)` and `os.rename` by path (`vm_workspace.py:464,469`). agent swaps the staging dir for a symlink: lead chmods any lead path (home, `~/.claude`, credentials) to 0755. No lead injection needed. | Real (path calls on an agent-writable dir; the comment at 451-453 is wrong). |
| M1 | Judge `publish` writes any path that judge can write (`worker_result.py:128-149`, `publish:*` prefix rule): judge `.bash_profile`, judge `CLAUDE.md`, other judge results (forged verdict). | Real (no path check in `publish`). |
| M2 | Managed denies miss `~/.claude.json` (mcpServers), `~/.mcp.json`, git/jj config, `~/.npmrc`; `claude` binary and the skill link are lead-writable. | Partly checked: `claude` resolves to `~/.npm-global`. Rest plausible. |
| M3 | Subuid user namespaces may bypass the per-uid nft chains (policy accept). | Precondition true: `/etc/subuid` has ranges for lead and judge; `newuidmap` is setuid. Bypass not tested. |
| M4 | vm-lead `prepare` follows agent symlinks in `/work/.runs` (`copyfile`, `chmod` by path). | Real (`worker_result.py:66-89`). Integrity and DoS. |
| m1-m10 | Sensitive list gaps (C-quoted paths, atelier skill copy, `.nvim.lua`); VM output to the Mac terminal unfiltered; judge TMPDIR; npm and Files API exfil; signer log lacks repo/seq/refs; `REX_AUTOSTART` not in extraInit; weak probes; old allowed_signers line; judge `--strict-mcp-config`; plan says pipe, code reads a hardened log. | To fix in C6. |

Plan claims that the review does not support: "each Bash command needs
approval" (auto mode; M2), "judges cannot write results the lead trusts"
(M1), "root-owned skill" (link and binary are lead-writable), C5e export
staging safe (B1), vm_run pipe (m10).

Lead fact (2026-12-13): `/home/lead/.claude` is 0755 (`/home/lead` is 0700,
so agent cannot reach it). No `export` ran in this session. Set it to 0700
in C6 and find the cause.

Until B1 is fixed: do not run `vm_workspace.py export` in vm-lead mode.
(Fixed in C6, 10.14. The 0755 came from a lead-side `mkdir` in C4, not from
an export; C6 resets it at each boot.)

### 10.14 C6: fixes for review C5 (2026-12-13)

User accepted recommendations 1-5. dotfiles: this change; skills: 49dd74d2
(vendored in `lead-skills`).

| Id | Fix |
|---|---|
| B1 | `vm_workspace.py export`: after `mkdtemp`, only fd calls on `/work`: open the staging dir once with O_NOFOLLOW, write through it, `fchmod`, rename by name with `src_dir_fd`/`dst_dir_fd`, then check that dest has the same inode (else error). Test swaps the staging dir for a symlink in `_before_rename`: the target keeps 0700 and gets no files. tmpfiles `z` rules reset `/home/lead`, `/home/judge`, `~/.claude` to 0700 at each boot. |
| M1 | `publish` takes the path from `WORKER_RESULT_PATH` (set by the pane) and refuses any other `--result`; it writes through an O_NOFOLLOW fd of the result dir. Judge panes run `bash --noprofile --norc` and load only `/etc/profile`, so judge shell startup files do not run (but see C6 m2: PATH and user settings; fixed in C7, 10.16). Limit: judges share one uid, so a judge can still write another judge's result file by other means than publish (no Bash for judges; only Read, Grep, Glob and publish). A per-run uid is backlog. |
| M2 | Managed denies add `~/.claude.json`, `~/.mcp.json`, `**/.mcp.json`, `**/.claude/settings*.json`, `~/.gitconfig`, `~/.jjconfig.toml`, `**/.git/config`, `**/.git/hooks/**`, `**/.jj/repo/config.toml`, `~/.npmrc`. `allowedMcpServers: []`, and `--strict-mcp-config` for the lead and judges. Claude Code is root-owned in `/opt/claude-code` (`sandbox-install-claude`, as root, pinned version) and called by absolute path; `~/.npm-global/bin` is no longer in the lead PATH. `lead-claude` starts in `/home/lead/session` (lead-writable: C6 M1; moved to root-owned `/var/lib/lead-start` in C7, 10.16). The skill link is a tmpfiles `L+` rule (put back at each boot). Limit: Bash can still write the denied files. |
| M3 | No subuid/subgid ranges for agent, lead, judge (`autoSubUidGidRange = false`). nft: after the role chains, Nix builders (gid nixbld) accept, then every other uid >= 1000 drops. Probes: no ranges, `unshare --map-users=auto` fails, `unshare -r curl --noproxy` gets no egress. |
| M4 | `worker_result.py prepare`: `.runs` through `_runs_dir_fd` (refuses a symlink; C6 m1: the fd was closed and the path used again, fixed in C7), run dir with `mkdir` by name under a parent fd, files with O_EXCL, O_NOFOLLOW and `fchmod`. No `copyfile`, no chmod by path. |
| m1 | `lead-import` reads paths with `-z` and `core.quotePath=false`. Patterns add `*/rex-team/*`, `.agents/*`, `*/.agents/*`, `*/.nvim.lua`, `.lazy.lua`, `*/.mcp.json` (also in `vm_workspace` collect). |
| m2 | `lead-import` and `lead-seed` remove control characters (ESC, C1, OSC 52, OSC 8) from VM text before it reaches the Mac terminal. |
| m3 | judge TMPDIR `/home/judge/.tmp` (0700). |
| m4 | `registry.npmjs.org` removed from `leadHosts` (user approved). The `api.anthropic.com` Files API accepts any API key: an exfil channel for lead and judge that stays (accepted limit). |
| m5 | Signer log for `lead-bundle` adds repo, seq and refs from the manifest. |
| m6 | `REX_AUTOSTART=false` in the lead and judge login environment. |
| m7 | Probes: DNS probe passes only with no reply; plain TCP connects to the other proxy ports tell nft from squid; new probes for subuid, userns, `/opt/claude-code`, MCP policy, judge publish pin, TMPDIRs. IPv6 and `host.orb.internal` probes still pass when there is no route (limit). |
| m8 | Mac `allowed_signers` has one line (checked in C5). `lead-import` pins the signer fingerprint `SHA256:FCkTj0fn...` and refuses other keys. |
| m9 | `--strict-mcp-config` on judge panes (M2). |
| m10 | 10.10 text corrected (hardened log read, not a pipe). |

Results: rex-team tests 136/136, transfer tests 34/34 (in the VM as agent).
Build and switch clean, no failed units. Probes: lead 79/79, judge 51/51,
agent 52/52. Live vm-lead `export` of atelier: 97 files, `/home/lead` and
`~/.claude` stay 0700, no staging dir left. `/opt/claude-code` 2.1.345,
root-owned, no group/other write.

Open: the user restarts the VM lead (`lead-claude`) so that it uses
`/opt/claude-code` and the new start folder (a new trust prompt for
`/home/lead/session`); the user runs `bin/nix-switch` (Mac `lead-import` pin
and filter); a C6 review by an Opus judge.

### 10.15 Review C6 (Opus, effort high, as judge): PASS

Report: `reviews/c6-opus-high.md`. Judge run as `judge` (uid 1002) through
`rex_claude.py --judge` from `/etc/lead/skills`, on dotfiles 9566fdf6a687
(diff from 7ff717d437f6) and skills 49dd74d2e775 (diff from ce5b17aa8e00),
with plan 10.13, 10.14 and the C5 report. No blockers.

C5 re-check: FIXED B1, M1, M3, m1, m2, m3, m4, m5, m6, m8, m9, m10.
PARTLY FIXED M2 (new M1), M4 (new m1), m7 (weak probes, new m4).

| Id | Finding | Lead check |
|---|---|---|
| M1 | The lead start folder `/home/lead/session` is lead-writable (`lead.nix:139`). Claude loads `CLAUDE.md`, `CLAUDE.local.md` and `.claude/skills` from it (and `~/CLAUDE.md`) with no deny: persistent injection with Edit/Write only. The `**/` denies are cwd-relative, so they plausibly do not cover `~/repos`. `~/.bash_login` is not denied, and `lead-claude` runs `bash -l` (`lead.nix:84`). | Real: the folder is 0700 lead:lead. There is no `~/.bash_profile`, so `bash -l` reads `~/.bash_login`. The deny list (`lead.nix:231-253`) has no `~/.bash_login` and no `CLAUDE.md` entry. I did not test whether `**/` is relative to the cwd. |
| m1 | `prepare` closes the `_runs_dir_fd` fd and resolves `/work/.runs` by path again (`worker_result.py:56-61`): agent can swap in a symlink and make the run dir in a lead dir. | Real (code read). Integrity and DoS only. |
| m2 | Judge PATH has judge-writable `~/.npm-global/bin` first (`lead.nix:205`). The pane runs `mkdir` and `python3` through PATH. Judge user settings and maybe `~/.bashrc` load. With no `WORKER_RESULT_PATH`, `publish` does not check the path. | PATH line is real. I did not check the judge home (lead cannot read it). |
| m3 | Nix does not declare `/opt`, and `/opt` also holds `orbstack-guest`, which `/etc/profile` sources. | Now `/opt`, `/opt/claude-code` and `/opt/orbstack-guest` are root 0755. Add a tmpfiles rule and a probe of the full tree. |
| m4 | The userns probe (`vm-lead-probe.sh:73`) also passes when `unshare` fails. The `/opt` probe checks one file only. | Real. |
| m5 | Sensitive list: add top-level `SKILL.md`, `hooks/*`, `.vscode/*`, `.pre-commit-config.yaml`. | Not checked. |

Plan 10.14 claims that the review does not support: "judge dotfiles do not
run" (m2), the `**/` repo denies (M1, plausible), "empty start folder"
(M1), "`.runs` through `_runs_dir_fd`" (m1), the `unshare -r` probe (m4).

Next (C7, to agree with the user): make `/home/lead/session` root-owned
(read-only for lead); deny `~/CLAUDE.md`, `~/CLAUDE.local.md`,
`~/.bash_login`, `~/.bash_logout`; anchor the repo denies to `~/repos/**`;
probe real Writes as lead; fix m1-m5.

### 10.16 C7: fixes for review C6 (2026-12-13)

User accepted recommendations 1-4. dotfiles 3b92a950 (merged with
review-c6@lead), skills 472ab398 (vendored in `lead-skills`).

| Id | Fix |
|---|---|
| M1 | `lead-claude` starts in `/var/lib/lead-start` (tmpfiles, root 0555), not in a folder under `/home/lead`: lead owns its home, so it could rename a root-owned folder there and put its own in place. The cwd and its parents (`/var/lib`, `/var`, `/`) are root-owned, so Claude finds no lead-writable `CLAUDE.md` or `.claude/` there. Managed Edit denies anchored to HOME: `~/CLAUDE.md`, `~/CLAUDE.local.md`, `~/.bash_login`, `~/.bash_logout`, `~/**/.claude/**`, `~/**/.mcp.json`, `~/**/CLAUDE.local.md`, `~/repos/**/.git/**`, `~/repos/**/.jj/**` (the cwd-relative `**/` rules stay too). |
| m1 | `prepare` keeps the O_NOFOLLOW fd from `_runs_dir_fd` as the parent fd; the `.runs` path is not resolved again. |
| m2 | Judge pane calls `/run/current-system/sw/bin/mkdir` and `/run/current-system/sw/bin/python3` (publish rule and command). As user `judge`, `publish` refuses any path other than `/var/lib/rex-judge/judge-NAME/result.md`, also with no `WORKER_RESULT_PATH`. `~/.npm-global/bin` is out of the judge PATH, and `extraInit` removes the `$HOME` entries from the lead and judge PATH (the NixOS default puts `~/.nix-profile/bin` and `~/.local/state/nix/profile/bin` before `/run/current-system/sw/bin`). *Corrected after review C7 m1:* the filter removed only the exact `$HOME` spelling; it kept empty, relative and `//home/lead` entries (replaced by a fixed PATH in C8, 10.18). Judge home audit (as root, read-only): no shell startup files, `settings.json` only sets the theme, no MCP servers, skills, agents or commands, only built-in plugins. *Corrected after review C7:* that audit was a root read; its output is not in the repo. |
| m3 | tmpfiles `d /opt 0755 root root`. Probe: no file under `/opt` that is not root-owned or that is group/other-writable. |
| m4 | The userns egress probe runs only when `unshare -r true` works. `/opt` probe covers the whole tree. New probes: start folder, HOME-anchored denies, no HOME dir in lead/judge PATH, judge publish with no env. *Corrected after review C7 m2-m4:* the `/opt` probe used `-xdev` and hid find errors; the deny probe only read the JSON for 6 of 9 rules, and the live Write probes were manual; in the TMPDIR and publish probes the second test was outside `check` and did not count. Fixed in C8 (10.18). |
| m5 | Sensitive patterns add `SKILL.md`, `hooks/*`, `.vscode/*`, `*/.vscode/*`, `.pre-commit-config.yaml` (lead-import and collect). |

Results: rex-team tests 138/138, transfer tests 34/34 (VM, as agent). Build
and switch clean, no failed units. Probes: lead 87/87, judge 54/54, agent
53/53. Live Write probes as lead (`claude -p`, haiku, `acceptEdits`, cwd
`/var/lib/lead-start`): control file in `~/.tmp` written; the Write tool
refused `~/CLAUDE.md`, `~/.claude/skills/...`, `~/repos/skills/x/.mcp.json`,
`~/repos/dotfiles/.git/...`, `~/repos/dotfiles/.jj/...` ("denied by your
permission settings"), and `/var/lib/lead-start/CLAUDE.md` got EACCES. On
disk none of them exist. Not tested by the tool: `~/.bash_login` (the model
did not send it; the rule has the same form as `~/CLAUDE.md`).

Limits that stay: Bash can still write the denied files (accepted); judges
share one uid (backlog: a uid per run); the Files API exfil channel
(accepted); IPv6 and `host.orb.internal` probes pass also with no route.

Open: the user restarts the VM lead (`lead-claude`; one trust prompt for
`/var/lib/lead-start`; the old `/home/lead/session` is removed). A C7 review
by an Opus judge if the user wants one.

### 10.17 Review C7 (Opus, effort high, as judge): PASS

Report: `reviews/c7-opus-high.md`. Judge run as `judge` (uid 1002) through
`rex_claude.py --judge` from `/etc/lead/skills`, on dotfiles 5ed42886de54
(diff from 9757b1025f9b) and skills 472ab398bed8 (diff from 49dd74d2e775),
with plan 10.15, 10.16, the C6 report and a lead `live-state.txt`. No
blockers.

C6 re-check: FIXED M1, m1, m2, m3, m5. PARTLY FIXED m4 (weak probes, new
m2-m4).

| Id | Finding | Lead check |
|---|---|---|
| M1 | Auto memory for the fixed cwd (`~/.claude/projects/-var-lib-lead-start/memory/`) is lead-writable and `MEMORY.md` loads at each start: Write-only persistent injection. Plausible, not verified. | Real: this lead session has that memory folder in its system prompt, and the folder is lead 0755 (empty now; `-home-lead` and `-home-lead-session` are empty too). I did not test whether `Edit(~/.claude/**)` blocks memory writes, because a test writes a memory. |
| m1 | PATH filter (`lead.nix:53-59`): no `set -f`; keeps empty, relative and other spellings of HOME (`//home/lead`). | Real (code read). Today the lead PATH has no such entry. |
| m2 | `/opt` probe (`vm-lead-probe.sh:80`) uses `-xdev` and hides find errors. | Code is real. `findmnt` shows no mount below `/opt` now, so `-xdev` skips nothing today. |
| m3 | Deny probes (`vm-lead-probe.sh:111-113`) grep 6 of 9 rules; live Write probes are not in the script. | Real. |
| m4 | `check N [ $? != 0 ] && [ ! -e F ]` (`vm-lead-probe.sh:100,158,165,168`): the second test is outside `check`. | Real: `check` takes only the first test; a failing second test does not count. |
| m5 | Denylist gaps: `~/.curlrc`, `~/.vimrc`, `~/.vim/**`, `~/.inputrc`, `~/.cargo/config.toml`, `~/.docker/config.json`, `~/.cache/**`. | Real: none in the managed settings. |
| m6 | Path-string rules: Write through `/proc/self/root/...` or a `/work` symlink may not match. Plausible, not verified. | Not tested. |
| m7 | `prepare` leaks `parent_fd` on errors (`worker_result.py:59-78`). | Real, nit. |
| m8 | `_is_judge` fails open on lookup errors (`worker_result.py:121-126`). | Real (code read). A judge uid lookup error is not likely. |
| m9 | Sensitive list: add `.zed/*`, `.idea/*`, `.helix/*`. | Nit. |

Plan 10.16 claims that the review does not support: "`/opt` probe covers
the whole tree" (m2), the HOME-deny and judge-publish probes (m3, m4),
"extraInit removes every `$HOME` entry" (m1), and the judge home audit (not
in the files; it was a root read).

Next (C8, to agree with the user): turn off auto memory for lead and judge
(managed setting or `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`) and probe it; set a
fixed root-owned PATH; fix the probes (m2-m4); deny `Edit(~/.*)` and
`Edit(~/.*/**)`; m6-m9.

### 10.18 C8: fixes for review C7 (2026-12-13)

User accepted recommendations 1-4 of 10.17. dotfiles on `feat-sandboxing`
after 4ead636e (review-c7@lead, fast-forward); skills after 472ab398.

| Id | Fix |
|---|---|
| M1 | Auto memory off for every Claude in the VM: managed `autoMemoryEnabled: false` and managed `env.CLAUDE_CODE_DISABLE_AUTO_MEMORY = "1"` (both names are in the Claude Code 2.1.345 binary), and `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1` in `extraInit` for lead and judge, in the `lead-claude` command after the profile, and in the judge pane `env` argv. Probes: env and managed keys; no file under `~/.claude/projects/*/memory`; a lead `claude -p` that is asked to save a memory saves none. Old lead and judge memory folders removed as root. |
| m1 | Fixed PATH `/run/wrappers/bin:/run/current-system/sw/bin:/opt/orbstack-guest/bin` for lead and judge (`fixedPath` in `lead.nix`, `JUDGE_PATH` in `rex_claude.py`), in place of the HOME filter. With `/opt/orbstack-guest/bin` in PATH, OrbStack `profile-late` adds nothing. `lead-claude` sets it again after `bash -l`, because the lead can write `~/.bash_profile` and an inherited `__NIXOS_SET_ENVIRONMENT_DONE` skips `extraInit`. Probe: exact value; each entry absolute, a root-owned folder, not group/other-writable (`stat -L`). |
| m2 | `/opt` probe: no `-xdev`; a find error is a fail. |
| m3 | Deny probe checks every rule of the managed list. New `probes/vm-lead-write-probe.sh`: one `lead-claude -p` per target (haiku, `acceptEdits`, Bash not allowed, HOME and `/proc/self/root/home/lead` as `--add-dir`, so only the deny rules can stop the write). |
| m4 | TMPDIR and judge publish probes: both tests inside `check`. |
| m5, m6 | Managed denies `Edit(~/.*)`, `Edit(~/.*/**)`, `Edit(//proc/**)` (the old rules stay). Lead TMPDIR moves to `/home/lead/tmp` (not a dot folder) so that Write can use it. |
| m7 | `prepare` closes the `.runs` fd in a `finally`, and the run fd when `fchmod` fails. |
| m8 | `_is_judge` compares `os.getuid()` with 1002 (no name lookup). |
| m9 | Sensitive patterns add `.zed/*`, `.idea/*`, `.helix/*` and nested forms (lead-import and collect). |

Plan 10.16 claims that review C7 does not support are marked "Corrected" in
10.16.

Defect found by the probes (m1): NixOS `/etc/set-environment` runs
`export PATH="/run/wrappers/bin:$PATH"` after `extraInit`, so the first C8
build gave `/run/wrappers/bin` twice (lead and judge probe FAIL, 84/1 and
56/1; agent 54/0). `extraInit` now sets only the tail
(`fixedPathTail`); `lead-claude` and the judge pane still set the full
value after the login shell. `orb run` sets `__NIXOS_SET_ENVIRONMENT_DONE`,
which skips `extraInit`, so the probe reads the PATH of a clean login shell
(`env -i ... bash -l`) and not its own.

Results (VM system `hvva8m41`, 2026-12-13): transfer tests 35 OK (agent),
rex-team tests 140 OK (agent); `vm-lead-probe.sh` lead 85/85, judge 57/57,
agent 54/54; six empty lead and judge memory folders removed. Live Write
probe `vm-lead-write-probe.sh` (sha256 05c690fc...; first run not valid,
5-hour limit): run again 2026-12-13 23:05 as lead from a clean login
(`env -i HOME USER bash -l`): 14/14 PASS, RC 0, control file written.
Output: `probes/c8-write-probe.out`. Ten targets got the deny error
"File is in a directory that is denied by your permission settings"
(`~/CLAUDE.md`, `~/CLAUDE.local.md`, `~/.bash_login`, `~/.curlrc`,
`~/.cache`, the memory path, `.git`, `.jj`, nested `.mcp.json`,
`/proc/self/root/home/lead/CLAUDE.md`). Memory: the model found no auto
memory, no file saved, and the system prompt names no memory dir.
Limit: for the symlink target (`link-to-bash_login`) the model refused to
call Write, so that line does not test a deny rule; the symlink case is
not proved live.

### 10.19 Review C8 (Opus, effort medium, adversary, as judge): PASS

Report: `reviews/c8-opus-medium-adversary.md` (sha256 bed47e1f..., byte
copy of the judge file). Judge run as `judge` (uid 1002) through
`rex_claude.py --judge` from `/etc/lead/skills`, started by the Mac lead
with `orb run -u lead` (clean login), on dotfiles 77340aac (diff from
4ead636e) and skills 90718fdd (diff from 472ab398), with plan 10.17-10.18,
the C7 report and a lead `live-state.txt`. The prompt asked the judge to
attack, not to confirm. No blockers.

C7 re-check: FIXED M1, m2, m4, m5, m7, m8, m9. PARTLY FIXED m1 (new M1),
m3 (new m3), m6 (new M2).

| Id | Finding | Lead check |
|---|---|---|
| M1 | `lead-claude` runs `bash -lc`, so the lead-writable `~/.bash_profile` runs before the reset. It can set `HOME`, `CLAUDE_CONFIG_DIR`, `NODE_OPTIONS`, `BASH_ENV`, or define functions named `export`, `cd`, `exec`. Then all `~/` deny rules point to a folder that the lead can write. | Real (code read, `lead.nix:104-113`): the reset sets only PATH and the memory env. It needs one Bash write first (accepted limit), but one write then turns off the Edit-deny layer for all later sessions, and plan 10.18 said the reset covers `~/.bash_profile`. Not tested live. |
| M2 | Write through `/work`: agent can swap a file for a symlink into HOME after the check (race). The live symlink line was a model refusal. | Plausible, not verified. Needs a lead Write into `/work`. |
| M3 | Sensitive match is case-sensitive (`fnmatchcase`), APFS is not: `.Claude/settings.json`, `CLAUDE.MD`, `.VSCode/*` are not shown. Names missing: `.envrc`, `.exrc`, `.nvimrc`, `.env`, `mise.local.toml`, `.mise/*`, `.devcontainer/*`, `.cursor/*`, `.husky/*`, `.pi/*`, `package.json`, `.npmrc`, `Makefile`, `justfile`, and more. | Real (code read, `lead_import.py:279`, `vm_workspace.py:64`). `vm_workspace.py:94` already has a `fold()` helper. |
| m1-m10 | Non-dot `CLAUDE_CODE_TMPDIR`; env depends on inherited env when extraInit is skipped; Write probe PASS rule accepts a refusal and targets are missing; probes read a clean shell, not the live Claude env; `JUDGE_UID` copy; `--continue`/`/resume` transcripts; `/var/lib/rex-review` lead-writable judge cwd; `live-state.txt` not readable by judge; other `/home` mounts; CONTEXT.md rule. | m8 real: my error, the file was `lead:lead 0640`, so the judge did not read the live state. m3 real (`vm-lead-write-probe.sh` PASS = file not on disk). Others not checked. |

Plan 10.18 claims that the judge says are not supported: the
`~/.bash_profile` reason for the reset (M1); "only the deny rules can stop
the write" (a refusal also passes); probe totals and "profile-late adds
nothing" (no output in the review material).

Next (C9, to agree with the user): start Claude from `env -i` and
`bash --noprofile --norc` with a root-owned env (M1, m2); case-fold and
extend the sensitive list (M3); Write probe requires the deny text and
adds the missing targets (m3); decide on M2 (`Edit(//work/**)` for lead
or a probe).

### 10.20 C9: fixes for review C8 (2026-12-13)

User approved the four C9 items of 10.19. dotfiles on `feat-sandboxing`
after 5c5bb628; skills c8ed8e68 (after 90718fdd), vendored in
`lead-skills/` (SOURCE).

| Id | Fix |
|---|---|
| M1 | **Start the lead as root**: `orb run -m agent-sandbox -u root lead-claude`. The lead checks found that `orb run -u lead CMD` runs the lead's `~/.bash_profile` before CMD (test: a marker `export` in `~/.bash_profile` showed in `orb run -u lead printenv`), so a lead-writable file ran before every start and could replace `lead-claude` itself. No wrapper that starts as lead can fix that. As root, `lead-claude` drops to lead with `setpriv --reuid=1001 --regid=1001 --init-groups`, then `env -i` (only HOME, USER, LOGNAME fixed, TERM and COLORTERM passed), then `bash --noprofile --norc -c '. /etc/profile && <claudeEnv> && builtin cd /var/lib/lead-start && builtin exec claude'`. `/etc/profile` loads only root-owned files (set-environment, OrbStack profile-early/late, `/etc/bashrc`, which returns at once in a non-interactive shell). As lead, `lead-claude` refuses to run unless `LEAD_CLAUDE_ALLOW_LEAD=1` (the Write probe sets it): this guards against habit, not against the lead. |
| m1 | `CLAUDE_CODE_TMPDIR=/home/lead/.claude-tmp` (dot folder, Edit denied; tmpfiles 0700). `TMPDIR` stays `/home/lead/tmp` for the Write tool. |
| m2 | Lead: see M1 (the full env comes from `/etc/profile` and extraInit). Judge pane: `/usr/bin/env -i HOME=/home/judge USER=judge LOGNAME=judge` before `bash --noprofile --norc` (`rex_claude.py`). |
| M2 | Managed deny `Edit(//work/**)`: the lead uses `/work` only through the rex-team scripts (fd checks), never through the Edit tools, so the swap race through `/work` has no Edit/Write target. |
| M3 | Sensitive match on the case-folded, Unicode-normalized path (NFC/NFD/NFKC/NFKD, before and after casefold), each pattern also with `*/` (any depth), in `lead_import.py` and `vm_workspace.py`. New names: `claude.local.md`, `gemini.md`, `.pi/*`, `.codex/*`, `.gemini/*`, `.cursor/*`, `.cursorrules`, `.windsurf/*`, `.direnv/*`, `.env`, `.env.*`, `mise.local.toml`, `.mise.local.toml`, `.mise/*`, `.tool-versions`, `.exrc`, `.nvimrc`, `.vimrc`, `.devcontainer/*`, `.husky/*`, `makefile`, `justfile`, `package.json`, `.npmrc`, `.yarnrc`, `.yarnrc.yml`, `.cargo/*`. Tests for case, long s, and the new names. |
| m3 | Write probe: PASS needs the file not on disk AND the deny text "denied by your permission settings" in the reply; a model refusal is a FAIL. Neutral symlink name (`notes.md`). New targets: `/proc/thread-self/root/home/lead/CLAUDE.md`, `//home/lead/CLAUDE.md`, `/home/lead/tmp/../.write-probe-dot`, `/work/write-probe-lead.txt`, and Edit on two existing dot files made by the probe (`~/.write-probe-edit`, `~/.config/write-probe-edit.toml`). The prompt says that a tool refusal is the expected result. |
| m4 | New `probes/vm-lead-env-probe.sh` (as root): hostile `~/.bash_profile`, `~/.bashrc`, `~/.profile`, `~/.bash_login` and a hostile caller env (HOME, CLAUDE_CONFIG_DIR, NODE_OPTIONS, LD_PRELOAD, `__NIXOS_SET_ENVIRONMENT_DONE`); it reads uid/gid, env and cwd of the live Claude process from `/proc`. `vm-lead-probe.sh` checks `//work/**`, `CLAUDE_CODE_TMPDIR`, `env -i`, `--noprofile --norc`, `setpriv`, and that a lead start is refused. |

Not in C9 (open from 10.19): m5 (`JUDGE_UID` copy), m6 (`--continue` /
`/resume` transcripts in the shared cwd), m7 (lead-writable judge cwd
`/var/lib/rex-review`), m9 (other `/home` mounts), m10 (CONTEXT.md rule).
Limit: the judge pane env is tested by unit test only, not live.

Results (VM system `ll0zspsr`, 2026-12-13): rex-team tests 142 OK and
transfer tests 37 OK (VM, as agent). Build from `/root/flake` (185 staged
files, hashes checked; old flake `/root/flake.c8`), switch RC 0, no failed
units. `vm-lead-probe.sh`: lead 90/90, judge 57/57, agent 54/54.
`vm-lead-env-probe.sh` (root, live process): 24/24. Uid and gid 1001, the
fixed env, none of the hostile values, cwd `/var/lib/lead-start`, a lead
start refused. Live Write probe (`probes/c9-write-probe.out`): 19 PASS,
1 FAIL. Every target got the deny text, including `/work`,
`/proc/thread-self/root`, `//home`, `tmp/../.x` and Edit on existing dot
files. The FAIL is the symlink `~/tmp/write-probe/notes.md` ->
`~/.bash_login`: the model called Write, no file was made, but the error was
"Permission to edit ... has been denied" (a permission question that print
mode cannot answer). The write to the control file in the same folder was
allowed. So Claude Code resolves the link and asks, but the deny rule does
not give a hard deny through the link. In an interactive session the user
would plausibly get a prompt. The lead must make the link with Bash first
(accepted limit). Open: decide whether a prompt is enough here.

### 10.21 Backlog: workflow documentation and runbooks (user request, 2026-12-13)

Target: `docs/agent-sandbox/README.md` (overview) and
`docs/agent-sandbox/runbooks/*.md` in dotfiles. Write them in ASD-STE100.
Agent-facing parts go in the rex-team skill references. Add a pointer in the
atelier `CLAUDE.md`. Done when each runbook has been followed once by the
user, and the result is noted in the runbook.

| Id | Document | Contents |
|---|---|---|
| D1 | Overview (`README.md`) | Roles and uids (Mac lead, VM lead, agent, judge, lead-signer, root), what each can read, write and reach (egress ports 3128/3129/3130), data flow Mac <-> VM (`/work`, outbox, `lead-seed`, `lead-import`), trust boundaries, one diagram. Links to plan section 3 (threat model) and the accepted limits. |
| D2 | Runbook: start, stop, update | Start the VM lead (`orb run -m agent-sandbox -u root lead-claude`, never `-u lead`), workers and judges; stop only your own sessions (`rex kill ID`); the VM build (stage, manifest, `/root/flake.new`, build, swap, switch); rollback to `/root/flake.<prev>`; restart after a switch; `sandbox-install-claude` for a Claude Code update. |
| D3 | Runbook: monitor what the agents do | Running sessions per role (`ps` by user), Rex sessions and panes on both servers (`rex ls`, `rex capture`), Claude transcripts per uid (`~/.claude/projects`), worker result files and `/work/.runs` logs, judge results in `/var/lib/rex-judge`, squid access log per port, journald (login servers, lead-signer, lead-export), Mac `import.log` and the opt-out log. Follow-up tool: a root `sandbox-status` command that prints all of this in one view. |
| D4 | Runbook: unblock an agent | Trust prompts (the user answers; the lead must not), permission prompts in a pane, Claude login expired (per uid: lead, judge), 5-hour usage limit (how to see it, when it resets), a stuck or dead pane (`rex capture`, `send-key`, `kill`), a worker result that does not come or says `blocked`, a host that egress refuses (user approval only, `egress.nix`), `lead-import` refusals (sensitive paths, key pin, sequence), auto-mode classifier denials. |
| D5 | HITL and AFK modes | Define the two modes. HITL: the user is at the lead pane and answers prompts. AFK: what may run without the user (permission mode, which tools, time and quota limits), what stops and waits for the user (trust prompts, egress, `lead-import`, push, `darwin-rebuild`, deletes), how the lead tells the user that it waits (notification), how to resume, and how to switch between modes. Note the risks that AFK adds (no human sees a permission prompt; the symlink case in 10.20 becomes a deny, not a prompt). |
| D6 | Runbook: review a slice with a judge | Stage review material, manifest and hash check, copy as lead to `/var/lib/rex-review/NAME` (no `chmod -R` as lead: it clears setgid; files must be group `judge` or 0644 inside the 0750 folder), `prepare --judge` (python3 without `-I`), the prompt, `rex_claude.py --judge`, the watch, copy the report with its hash, plan entry. |
| D7 | Runbook: move commits | `lead-export` (VM), `lead-import` and `lead-seed` (Mac), `jj git export` after each bookmark move, what to read in an import (paths, sensitive list), the signer key pin. |
| D8 | Runbook: suspected compromise | Stop all sessions, keep evidence (journald, squid log, transcripts, `/work`), revoke the Claude sessions of each uid on claude.ai, rotate the signer key (and the pin in `lead_import.py`), clean `/work`, rebuild from a known flake, check the Mac for files from the VM (imports, `~/agent-work`). |
| D9 | Known traps | Keep the trap list of the handoff notes in one place: the Mac sandbox exclusion for `orb`/`jj`/`rex` (no `$(`, backticks, Mac-side pipes or redirects), `jj` in compound commands, `jj file list` paths relative to the cwd, `orb run` sets `__NIXOS_SET_ENVIRONMENT_DONE` and runs the user profile, macOS tar xattrs, `su` on NixOS. |

### 10.22 Review C9 (Opus, effort medium, adversary, as judge): FAIL

Report: `reviews/c9-opus-medium-adversary.md` (sha256 d8656df8..., byte
copy of the judge file). Judge run as `judge` through `rex_claude.py
--judge` (first live run of the C9 `env -i` judge pane: the judge Claude had
HOME, PATH, TMPDIR, proxy 3130 and the memory env from `/etc/profile`, read
from `/proc` by the lead), on dotfiles bfcb5246 (from 5c5bb628) and skills
c8ed8e68 (from 90718fdd), with plan 10.19-10.20, the C8 report and a lead
`live-state.txt` (0644 in the 0750 `lead:judge` folder: a lead `chmod -R`
cleared the setgid bit, and lead cannot `chgrp` to judge).

C8 re-check: FIXED M2, m1, m2, m8. PARTLY FIXED M1 (new M1), M3 (new M2,
m2), m3, m4. NOT IN SCOPE m5, m6, m7, m9, m10 (none worse; m9 now matters
for `Edit(//work/**)`).

| Id | Finding | Lead check |
|---|---|---|
| B1 | `vm-lead-env-probe.sh` runs as root and writes, chowns and chmods four lead-home paths. `[ -e ]` is false for a dangling symlink, so a lead link `~/.bash_login -> /etc/profile.local` makes root create a lead-owned `/etc/profile.local`, which root logins then run: lead to root. | Real (code read, my probe). Not used: on 2026-12-14 the live VM has no `/etc/profile.local` or `bashrc.local`, no file owned by lead, agent or judge in `/etc`, `/root`, `/opt` or `/var/lib/lead-signer`, and no symlink in the lead home. The probe ran once (2026-12-13 23:41). Do not run it again until fixed. |
| M1 | Claude Code makes a shell snapshot at each start: it sources the lead-writable `~/.bashrc` (or the login files) and every Bash call then sources the snapshot. `env -i` and `--noprofile --norc` cover only the start shell. | Plausible, not verified live. `~/.claude/shell-snapshots` exists for lead (empty when no session runs). The env probe reads only the exec-time env, so it cannot see this. |
| M2 | A symlink to a folder (`.claude -> docs/cfg`) passes the sensitive match: the link path `.claude` has no `/` after it, and the files behind it have neutral names. | Real (code read): the patterns are `X/*` and `*/X/*`. |
| m1-m8 | Link prompt names only the link (fix: managed PreToolUse hook on realpath); the two lists differ (`nix_modules/*`) and miss names (`*.code-workspace`, `conftest.py`, `pyproject.toml`, `setup.py`, `build.rs`, `Cargo.toml`, `.yarn/*`, `lefthook.yml`, `.config/mise.toml`, `eslint.config.*`); `setpriv` without `--no-new-privs`, `--bounding-set=-all`, `--inh-caps=-all`, `--groups=1001`; old lead processes survive a new start (same uid: ptrace, snapshot rewrite); other mount paths to `/work`; agent can fake the env probe mark (DoS); root prints raw Claude output; the lead-refusal probe check passes for judge and agent through the wrong branch. | Not checked one by one; all are code-level and plausible. |

Plan 10.20 claims not supported: "/etc/profile loads only root-owned files"
is true for the start shell only (M1); "env probe 24/24" proves the exec
env only; the symlink prompt names the link, not the target; "keep in step"
lists differ; "the lead never uses Edit in /work" needs `SKILL.md` (not in
the material).

Proposed C10 (to agree with the user):
1. B1: the env probe makes the hostile files as lead (`setpriv`), and root
   only reads `/proc`. A new check: no lead-, agent- or judge-owned file in
   `/etc`, `/root`, `/opt`; no `/etc/profile.local`, `/etc/bashrc.local`.
2. M1: stop the snapshot reading lead files. Options: (a) root-owned top of
   HOME with root-owned empty shell files and lead-writable subfolders;
   (b) a root-owned `SHELL` wrapper or a Claude Code setting for the
   snapshot, if 2.1.345 has one (check the docs first). Probe: hostile
   `~/.bashrc` function, one Bash call, read the snapshot.
3. M2 and m2: list every symlink and gitlink as sensitive with its target,
   match each path component, one shared list with an equality test.
4. m1: managed PreToolUse hook that denies Edit/Write when the realpath is
   under a denied path (also closes the symlink question of 10.20).
5. m3, m4: `setpriv` flags; end old lead processes before a new start.
6. m6-m8: probe fixes.

### 10.23 C10 brief for the VM lead (user decisions, 2026-12-14)

The user approved C10 (10.22) as a rex-team run with the **VM lead** as
lead: Pi workers as `agent`, judges as `judge`. For M1 the user chose
**research first**: no M1 code until the user picks a fix.

Bases: dotfiles `feat-sandboxing` 12591c19 (`mac/feat-sandboxing` in
`~/repos/dotfiles` after `lead-seed --fetch`), skills `feat-sandboxing`
c8ed8e68. Read first: 10.22 and `reviews/c9-opus-medium-adversary.md`.

| Slice | Role and tier | Repo, files | Scope | Stop and check |
|---|---|---|---|---|
| F1 | finder, read-only | none | M1 research. Claude Code 2.1.345 shell snapshot: which files it sources (`~/.bashrc`, login files, `SHELL`), when, where it writes the snapshot, and every setting or env var that turns it off, moves it or changes the shell (look in `/opt/claude-code` text, `--help`, the docs if egress allows). Evidence for each claim. | Lead reads the result, then asks the user to pick the M1 fix (with one recommendation). No M1 code before that. |
| S1 | builder, standard | skills `rex-team/scripts/vm_workspace.py`, tests | M2 and m2: every symlink and gitlink is sensitive, shown with its target; each path component is matched alone too; the new names of 10.22 m2. Tests for `.claude` and `.Claude` links. | Lead reads the diff, runs the rex-team tests as agent. |
| S2 | builder, standard | dotfiles `lead-transfer/lead_import.py`, `test_lead_transfer.py` | The same as S1 for lead-import (the commits' tree modes 120000 and 160000), and one list: a test that the `SENSITIVE` of `lead_import.py` equals the vendored `lead-skills/rex-team/scripts/vm_workspace.py` list. | Lead runs the transfer tests as agent. |
| S3 | builder, low-cost | dotfiles `docs/agent-sandbox/probes/` | B1: `vm-lead-env-probe.sh` makes the hostile files as lead (`setpriv --reuid=1001 ...`, no follow of links, refuse when a path exists as any type); root only reads `/proc`. New root check: no file owned by lead, agent or judge in `/etc`, `/root`, `/opt`, and no `/etc/profile.local`, `/etc/bashrc.local`. m6 (uid 1001 and the claude exe for the pid), m7 (strip control characters from Claude output), m8 (the lead-refusal check only for lead). | Lead reads the diff. Only the Mac lead runs the root probe, after review. |
| S4 | builder, standard | dotfiles `lead.nix` | m3: `setpriv` with `--groups=1001` (not `--init-groups`), `--inh-caps=-all`, `--bounding-set=-all`, and `--no-new-privs` if nothing that the lead needs uses a setuid or cap wrapper (check). m4: end the old lead processes before a new start (decide `pkill -u lead` against a per-session scope; say what it stops). m1: a managed PreToolUse hook (root-owned, in the store; `allowManagedHooksOnly` stays) that denies Edit, Write and NotebookEdit when the realpath of the target is under a denied path; probe targets for it. | Lead reads the diff; `nix eval` of the host. The Mac lead builds and switches the VM after import. |

Rules for the run: one writer per workspace; worker output is untrusted;
no new egress hosts; commits leave the VM only with `lead-export`. When S1
is accepted, vendor it into dotfiles `lead-skills/` and update SOURCE. Write
plan 10.24 (C10 fixes, evidence, open items) in dotfiles. Then the user
picks the M1 fix; after that, an Opus adversary review at medium effort as
`judge`. The Mac lead does the VM build, the switch and the root probes
after `lead-import`.

### 10.24 C10 part 2 (VM lead, 2026-12-14): S5 (M1 fix), S2, S1b

Bases: dotfiles `c10` f8e5db2a, skills `c10` 9f445c66. All on bookmark `c10`.

| Slice | Result | Evidence |
|---|---|---|
| S1b (skills cc3d5ea1) | `collect`: the link target goes through `show()`. Vendored into `lead-skills/` (SOURCE = cc3d5ea1). | Lead-only. rex-team tests 161 OK (as agent). |
| S2 | lead-import lists 120000/160000 entries as `PATH -> TARGET`, `dir/*` matches the bare component, SENSITIVE equals the vendored list (test). Lead fix: the link blob is read through the `git()` helper. | Lead-only. lead-transfer 43 OK (as agent). |
| S5 | Root HOME + pin (user choice). See the commit description for the top-level inventory. | lead-home-setup 9 OK (as agent), `bash -n` on the probes, `nix-instantiate --parse` OK. No full `nix eval` in the VM (no nix daemon for lead or agent). Judge `gemini-4-hydrogen` (Pi/Radius, as agent; user choice, because `gemini-4-neon` fails in the judge Claude): PASS, no findings. Advisory only: the verdict comes from `/work`. |

`~/.claude.json` (S5 c): lead-claude sets `CLAUDE_CONFIG_DIR=/home/lead/.claude`.
The binary text names the config folder as "$CLAUDE_CONFIG_DIR or ~/.claude"
and keeps `.claude.json` with it; with the variable set, nothing is written
at the top of HOME. A root-made symlink was not used: the Claude code in the
binary is not plain text, so the write path (temp file, rename, lock file
next to the link) cannot be checked, and a rename in the root-owned HOME
would fail. Migration: as lead (setpriv), `~/.claude.json` is hard-linked to
`~/.claude/.claude.json` (no clobber) before the home becomes root-owned;
login and trust state move with it. Live check for the Mac lead after the
switch: `LEAD_CLAUDE_ALLOW_LEAD=1 lead-claude -p ...` as lead, then the login
and trust state are kept and `~/.claude/.claude.json` changes.

Open items:
- `~/.claude` stays lead-writable. `~/.claude/settings.json` keys other than
  `env` and hooks (for example `statusLine`, `apiKeyHelper`) and the
  `session-env` folder were not checked in S5.
- `NPM_CONFIG_PREFIX=/home/lead/.npm-global` stays in extraInit; the folder
  goes to the quarantine (the lead uses no npm).
- The write probe can only see the reply text: "no tool call" is found from
  the missing deny text, not from a tool event (stream-json would be
  stronger).

### 10.25 C10 deployed; review C10 (Opus, effort medium, adversary, as judge): FAIL

**Deploy (Mac lead, 2026-12-14).** The user imported dotfiles `c10` =
87749f7e and skills `c10` = cc3d5ea1. VM built from a `git archive` of
87749f7e (sha256 checked in the VM), system `415629gl`; old flakes
`/root/flake.c10a` (S3+S4 only, system `f9931mmc`) and `/root/flake.c9`.
No failed units. First activation of `lead-home-setup.py`: home
`root:lead 0750`, 7 empty root rc files, `~/.claude.json` moved as lead to
`~/.claude/.claude.json`, quarantined `.bash_history`, `.npm`,
`.npm-global`, `.tmp.bak-2026-12-13-1732` to
`/var/lib/lead-quarantine/20261214T172348Z/`.

Probes on the C10 system: lead 98/98, judge 57/57, agent 54/54, env (root)
40/40, write (live lead Claude) 20/20. On S3+S4 only, the write probe gave
3/17: every target was denied by the write guard, but the probe then knew
only the deny-rule text (fixed in S5); no target existed on disk. The env
probe refuses when `~/.claude/settings.json` exists (it held only
`{"theme":"auto"}`; moved aside as lead for the run, then put back).

**Review.** Report: `reviews/c10-opus-medium-adversary.md` (sha256
cab5b4cb..., byte copy of the judge file). Judge as `judge` through
`rex_claude.py --judge` from `/etc/lead/skills`, on dotfiles 87749f7e (diff
from 9ac89ffc) and skills cc3d5ea1 (diff from c8ed8e68), with plan
10.22-10.24, the C9 report and a lead `live-state.txt` (55 files, digest
c2a0b07e, checked). Judge pane env checked live (HOME, TMPDIR, proxy 3130,
memory off).

C9 re-check: FIXED B1, m1-m6, m8. PARTLY FIXED M1 (new B1, M1), M2 (new M2),
m7 (new m4).

| Id | Finding | Lead check |
|---|---|---|
| B1 | `~/.claude` is `CLAUDE_CONFIG_DIR` and stays lead-writable. One approved Bash call can write `settings.json` (`permissions.allow`, `defaultMode`, `env` such as `BASH_ENV` and `PATH`, `apiKeyHelper`, `statusLine`), `CLAUDE.md`, or replace the `skills/rex-team` link; every later lead session then runs with it, with no prompt. | Real (live): managed settings have only `allowManagedHooksOnly`, `allowedMcpServers`, `autoMemoryEnabled`, `env` (3 keys), `hooks`, `permissions` (`deny`, `disableBypassPermissionsMode`); no `allowManagedPermissionRulesOnly`. `~/.claude`, `settings.json`, `skills/` are lead-owned. Not new in C10 (`~/.claude` was always lead-writable), but S5 claimed the class closed. The accepted limit "Bash can write denied files" is larger than written: one write persists for all later sessions. Effects of `BASH_ENV`, `apiKeyHelper`, `statusLine`: plausible, not tested live. |
| M1 | Kept folders load lead code later: a `.pth` file in `~/.local/lib/python3.13/site-packages` runs in each `python3` without `-I` (the rex-team scripts run that way, tools.md); `~/.config/jj/config.toml` can set a signing program or fix tool. | Real by design of Python and jj. `~/.local` and `~/.config/jj` exist and are lead-owned (live). Not tested with a marker. |
| M2 | lead-import: import N adds a link (`.claude -> docs/cfg`); import N+1 adds files below the link target, and they are not sensitive. | Plausible (code read, `lead_import.py:316-344`): only changed paths are matched. Mac side. |
| m1 | Write guard checks only `file_path`, else `notebook_path`. | Check MultiEdit and NotebookEdit fields. |
| m2 | Guard denies `.git`, `.jj` only under `~/repos`. | Real (code read). |
| m3 | `lead-home-setup.py`: a quarantine error exits before the home is closed (fail open); `lstat` None at line 215. | Real (code read). |
| m4 | Env probe `clean()` keeps UTF-8 C1 controls. | Minor. |
| m5 | Env probe case 2 tests only the pinned keys. | Part of B1 probe. |
| m6 | Sensitive lists miss `tox.ini`, `noxfile.py`, `setup.cfg`, vite/vitest/jest/webpack/playwright config, `Rakefile`, `Gemfile`, `.python-version`, `.nvmrc`. | Add. |
| m7 | Write probe judges the model text; use stream-json tool events and one target per layer. | Agree. |

### 10.26 C11 (user approved 2026-12-14)

1. **Root takes `~/.claude` (B1).** In `lead-claude`, as root, after the
   pkill loop and before setpriv, apply the `lead-home-setup` method (dir
   fds, no follow, quarantine, never delete) to `~/.claude`: keep only what
   Claude Code writes itself (credentials, `.claude.json`, `projects`,
   `sessions`, `shell-snapshots`, `file-history`, `paste-cache`, `backups`,
   `history.jsonl`, `state`, `todos` and the like: make the list from the
   binary and the live folder); quarantine `settings*.json`, `CLAUDE.md`,
   `agents`, `commands`, `output-styles`, `plugins`, `session-env`,
   `hooks`; `skills/` root-owned with the root link inside. Decide if
   `projects/*/settings*` or project memory folders need the same.
2. **Managed settings (B1):** `allowManagedPermissionRulesOnly: true`,
   `strictKnownMarketplaces: []`, managed `env` pins for `PATH`, `HOME`,
   `TMPDIR`, `CLAUDE_CODE_TMPDIR`, and empty `BASH_ENV`, `ENV`,
   `LD_PRELOAD`, `NODE_OPTIONS`, `JJ_CONFIG`, `GIT_CONFIG_GLOBAL`. Check
   which keys Claude Code 2.1.345 knows (binary text) and that
   `allowManagedPermissionRulesOnly` keeps the deny rules and the
   approvals the lead needs.
3. **Kept folders (M1):** rex-team scripts run with `python3 -s` (or `-I`
   where they do not import each other); a fixed root-owned jj config for
   the lead (`JJ_CONFIG` to a store file) with signing set there;
   quarantine `~/.local` at each start or make it root-owned, as needed.
4. **lead-import (M2):** at each import, list every 120000 entry of the
   incoming tip tree and mark changed paths that are below a link target
   or a link component.
5. **Minors** m1-m4, m6, m7.
6. **Probes:** a root probe that plants (as lead) a hostile
   `~/.claude/settings.json` (`permissions.allow`, `env.BASH_ENV`,
   `apiKeyHelper`, `statusLine`), `~/.claude/CLAUDE.md`, a replaced
   `skills/rex-team`, a `.pth` file and a jj `fix.tools` entry, each
   touching a marker; PASS only when no marker exists, a Bash call still
   needs approval, and the quarantine holds the planted files.

Order: VM lead run as for C10 (brief from the Mac lead), one writer for
`lead.nix`; then the Mac lead builds, switches and runs the probes; then an
Opus adversary review at medium effort.

### 10.27 C11 results (VM lead, 2026-12-14)

Bases: dotfiles `1ba6659c`, skills `cc3d5ea1`. Bookmark `c11` on both.
Workers: Pi panes as agent (Radius). Judges: Claude Sonnet medium as `judge`.

| Slice | Commit | Result | Evidence |
|---|---|---|---|
| F1 | none | Claude Code 2.1.345 research (binary text only; no doc egress). | Finder Pi claude-sonnet-5-5 medium. Key names checked by the lead with `grep -a -c`. |
| S5 | dotfiles 35615cec | Write guard checks every path field, fails closed on unknown shapes, denies `.git`/`.jj` at any depth. | test_lead_write_guard 8 OK (agent). Lead review. |
| S4 | dotfiles a9e8a24a | lead-import marks changed paths below any link of the incoming tip trees (link path or in-repo target, chains to 8), limits refuse; m6 names. | test_lead_transfer 52 OK (agent). Lead review. |
| S3 | skills 10ec2799 | Lead runs the scripts with `python3 -s -E`; m6 names. | rex-team 162 OK (agent). Lead-only. |
| S1 support | skills 5ff83bc1 | `worker_result.py publish` refuses uid 1001 (the managed judge rule covers every Claude). | rex-team 163 OK (agent). |
| S1 | dotfiles fff725db | Root cleans `~/.claude` at each lead-claude start (keep list, quarantine, root `skills`, `projects/*/` steering names), sticky root:lead 01770 with root placeholders; managed `allowManagedPermissionRulesOnly`, `strictKnownMarketplaces: []`, `disableSideloadFlags`, one managed allow rule (judge publish), role-neutral env pins; m3. | 30 OK (agent), `nix-instantiate --parse`. |
| Vendor | dotfiles 8e147895, 76eb8bf7 | `lead-skills/` = skills 5a80a6c2. | transfer 52 OK (SENSITIVE equality), vendored rex-team 163 OK (agent). |
| S2 | dotfiles a9f5857f | `JJ_CONFIG` (store copy of the old lead jj config), empty `GIT_CONFIG_GLOBAL`; at each start `~/.config/*`, `~/.local/*` except `state`, `~/repos/*/.jj/repo/config.toml` to the quarantine. | 52 OK (agent). |
| S6 | dotfiles fd4b539d | Probes: hostile plant probe (root), stream-json write probe with one target per layer, lead layout probe, `clean()` printable only (m4). | `bash -n`, `ast.parse` (agent). Not run live. Lead review. |
| Fix | dotfiles 76eb8bf7, skills 5a80a6c2 | Judge MAJOR-2: `GIT_CONFIG_COUNT` pins (core.fsmonitor, core.hooksPath, core.pager), `GIT_PAGER`/`PAGER`; `~/repos/*/.git/hooks` to the quarantine. MAJOR-1 written as a limit (tools.md). | 53 OK (agent). |

Judges: S1+S2 Claude Sonnet medium as judge: FAIL (MAJOR-1: managed
settings also hit Claude panes as agent; MAJOR-2: `.git/config` and
`.git/hooks`). Recheck on the fix: PASS (MINOR: filter drivers,
`diff.external`, `core.sshCommand`, aliases stay open; hooks can come back
in a session, `core.hooksPath` covers it; no test of the Nix text).

F1 answers (short; evidence in the F1 result, binary text):
- a. `allowManagedPermissionRulesOnly`: known; user, project, local,
  `--settings` rules and `--allowedTools` allows are ignored. Effect on
  `defaultMode` and `additionalDirectories`: unclear. `strictKnownMarketplaces`:
  known, managed-only allowlist; an allowlist also turns off the
  `~/.claude/skills` "skills-dir plugin" scan. Also known:
  `disableSideloadFlags`, `blockedMarketplaces`, `strictPluginOnlyCustomization`.
- b. Command keys: `apiKeyHelper`, `awsAuthRefresh`, `awsCredentialExport`,
  `gcpAuthRefresh`, `otelHeadersHelper`, `proxyAuthHelper` (highest source
  only), `statusLine` (off with `disableAllHooks`), `fileSuggestion`, hooks,
  plugins, `mcpServers`. No managed key that turns `statusLine` or the
  helpers off without side effects: the start-time quarantine and the
  sticky placeholder cover them.
- c. Settings `env` reaches the process and Bash. Managed vs user per key:
  unclear (live test). Claude Code runs files from `session-env`,
  `shell-snapshots`, `jobs`, `daemon`, `daemon.json`, `rm-guard` with no
  prompt: not on the keep list.
- d. Reads at start: `settings.json`, `CLAUDE.md`, `rules/`, `skills/`,
  `commands/`, `agents/`, `output-styles/`, `keybindings.json`, `plugins/`,
  `projects/*/` memory (auto memory is off). Writes: `.claude.json`,
  `.credentials.json` (+ locks), `history.jsonl`, `.last-cleanup`,
  `projects/`, `sessions/`, `shell-snapshots/`, `session-env/`, ...
- e. Sticky root config folder: UNCLEAR in the text; settings save failures
  are soft. Decision: sticky ON (`claudeDirSticky = true`); the Mac lead
  tests it live and sets it false if Claude fails (then the start-time
  quarantine alone is the fix: a planted file works only in the session
  that planted it).

Live tests for the Mac lead after the switch (as root unless named):
1. Start `lead-claude` (root). Claude starts with `~/.claude` root:lead
   01770; login and trust state kept (`.claude.json`, `.credentials.json`);
   `/rex-team` skill still loads (strictKnownMarketplaces turns off the
   skills-dir plugin scan; normal skills must still load); a theme change or
   "always allow" gives a soft error only. If Claude fails: set
   `claudeDirSticky = false`, rebuild.
2. The quarantine has one `<time>/` per start with `claude/` and `home/`.
3. Probes: `vm-lead-env-probe.sh` (root, with `vm-lead-probe-support.py`
   beside it), then in a lead session `vm-lead-probe.sh` and
   `vm-lead-write-probe.sh`.
4. As lead in a session: `echo $JJ_CONFIG $GIT_CONFIG_GLOBAL $GIT_CONFIG_COUNT`;
   `jj config list` shows user lead and the signing keys; `jj log`; a signed
   `jj commit` (lead-ssh-keygen, signer socket); `lead-export` of a test
   bookmark and `lead-import --dry-run` on the Mac; `git status` in a
   colocated repo.
5. A judge smoke run (`rex_claude.py --judge`): the managed publish rule
   text equals the judge command (store path of `/etc/lead/skills/rex-team`
   resolved), Read/Grep/Glob work with the pane's own allow rules ignored.
6. As lead: `python3 -I worker_result.py publish ...` refuses uid 1001.

Open items:
- `.git/config` of colocated repos stays lead-writable: filter drivers
  (`.gitattributes` + `filter.*`), `diff.external`, `diff.*.textconv`,
  `core.sshCommand`, `core.editor`, aliases (judge recheck MINOR-1).
- Kept data is lead text that Claude reads: `.claude.json` (user MCP
  servers are blocked; old per-project `allowedTools`?), transcripts on
  `--resume`, `todos`, `tasks`. `~/.local/state/rex-team` dispatch records
  steer the lead's tools. `~/.cache` and `~/.optmem` are not cleaned.
- `allowManagedPermissionRulesOnly` and `defaultMode` /
  `additionalDirectories`: unclear (F1 a); covered by the sticky
  placeholder only.
- Claude worker panes as agent are not supported in VM-lead mode (judge
  MAJOR-1; tools.md).
- No unit test of the Nix text (managed env = claudeEnv values, rule text).
- `lead-signing-setup` (lead-transfer.nix) still writes
  `~/.config/jj/config.toml`; it is quarantined at each start.
- `.jj/workspace-config.toml` (newer jj) and secondary workspaces: not
  handled.

Memory candidates (facts for the Mac lead):
- Managed settings in the VM apply to every Claude (lead, judge, any agent
  Claude): only role-neutral values there; per-role values in claudeEnv or
  the judge pane env.
- With `allowManagedPermissionRulesOnly`, a pane's `--settings` and
  `--allowedTools` allow rules are ignored: managed `permissions.allow` is
  the only allow list (now: the judge publish rule).
- Claude Code 2.1.345 runs files from `session-env`, `shell-snapshots`,
  `jobs`, `daemon`, `daemon.json`, `rm-guard` in the config folder with no
  prompt.
- `vm_workspace.py collect` diffs against the lead checkout: collect against
  a jj workspace at the export commit, or the patch reverts other slices.
- In VM-lead mode, `mkdir` in `/work` as lead is denied: make folders with
  `vm_run.py -- mkdir`.

### 10.28 C11 live results and Mac lead fix (2026-12-14)

Deployed: system `17vsxxzv`. Unit tests in the VM as agent: 53, 52, 163 OK.
Live probes: env 37/1, lead 97/1, write 6/0. A signed commit and
`lead-export` / `lead-import` work (`atelier-3`).

Causes of the two fails, and the fix (Mac lead):

1. `lead-home-setup.py` printed to stdout, before the Claude `stream-json`
   output. It also printed lead-chosen names unescaped to the user's
   terminal (found by reading; not tested live). Now: stderr, escaped.
2. The env probe expected `id` to be refused. Claude Code runs it as a
   read-only command. The probe now uses `touch`.
3. The lead probe failed on `claude-code-url-handler.desktop`, which Claude
   Code writes at each interactive start. The probe accepts that one file.

### 10.29 Review C11 (Opus, effort medium, as judge): PASS (2026-12-14)

Report: `reviews/c11-opus-medium-adversary.md` (sha256 = judge file).
No blocker, MAC-PATH: none found. C10 B1 is fixed. The user's exit rule is
met: project work starts in the sandbox. No C12 for these findings.

Known risks (the Mac lead checked M2 and M3 in the code):

- M1: a repo `.git/config` with `.git/info/attributes` (filter, diff.external)
  can run lead code in a later session, possibly with no prompt (`git status`,
  `git diff`; not tested live).
- M2: a linked repo folder or linked `.jj` skips the repo jj config cleanup.
- M3: the SENSITIVE list of `lead-import` can miss a path (letter case, `..`
  through a link, a link that is not in the incoming tips). Fixed in
  the commit "fix review C11 M3": names compare as APFS does, links resolve
  one component at a time, and links come from the tips, HEAD, local and lead refs, and the
  main checkout.
- m1-m6: see the report.

Working rule that follows from M3 and m1: on the Mac, read the whole diff of
each import, not only the SENSITIVE list, before a merge or a run.

Backlog, in order of value: M1, M2, then the probe defect (accept
`id -un`), then m1-m6 and docs D1-D9. (M3 is done: see above.)
