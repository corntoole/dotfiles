# Worker result

## Status
ready for review

## Changes
Review C6 of agent-sandbox (dotfiles 9566fdf6a687, skills 49dd74d2e775). No files changed.

## Checks or blockers
VERDICT: PASS

C6 closes the C5 blocker: vm-lead export uses only fd calls on /work, and a swapped staging dir is an error. Publish is pinned, subuid ranges are gone, nft drops other uids >= 1000. No new blocker. One major: the new lead start folder is lead-writable and the ** denies are relative to it, so Edit/Write can still persist with no Bash.

C5 findings re-check
--------------------

| Id | Status | Evidence | Still open |
|---|---|---|---|
| B1 | FIXED | vm_workspace.py:468 O_NOFOLLOW fd, 472 write via fd, 473 fchmod, 478 rename with dir fds, 480-482 inode check; lead.nix:141-144 | Test covers only a symlink swap at _before_rename. |
| M1 | FIXED | worker_result.py:153-164 pin, 174-193 dir fd; rex_claude.py:87-96 | With WORKER_RESULT_PATH unset, publish writes any path (no RESULT_DIR check). Judge PATH and user settings (m2). |
| M2 | PARTLY FIXED | lead.nix:84 /opt path and strict MCP, 228, 241-251, 148 | New M1. Bash: accepted. |
| M3 | FIXED | lead.nix:68-72,99,111,115; egress.nix:208,212 | Probe can pass with no test (m4). |
| M4 | PARTLY FIXED | worker_result.py:68-106 | TOCTOU at 56-61 (m1). |
| m1 | FIXED | lead_import.py:274-276, patterns | Gaps (m5). |
| m2 | FIXED | lead_import.py:83-90,152,398,406; lead_seed.py:85-92 | None. |
| m3 | FIXED | lead.nix:137,207 | None. |
| m4 | FIXED | egress.nix:25-32 | Files API accepted. |
| m5 | FIXED | lead_signer.py:73-90,109 | None. |
| m6 | FIXED | lead.nix:193,206 | None. |
| m7 | PARTLY FIXED | vm-lead-probe.sh:23,67,72-73 | IPv6/gateway weak (written); :73 vacuous; :99 one file; deny probe only greps. |
| m8 | FIXED | lead_import.py:72,320,396 | None. |
| m9 | FIXED | rex_claude.py:89 | Project CLAUDE.md in review dir: plausibly off by setting-sources user (not verified). |
| m10 | FIXED | plan.md:476 | None. |

Plan 10.14 claims
-----------------

- M1 "judge dotfiles do not run": too broad. /etc/profile puts judge-writable ~/.npm-global/bin first on PATH (lead.nix:205); the pane runs mkdir (rex_claude.py:94) and publish runs python3 through PATH; Claude loads judge ~/.claude/settings.json (setting-sources user) and plausibly sources ~/.bashrc for its shell snapshot (not verified).
- M2 "denies add **/.git/config, **/.git/hooks/**, **/.jj/repo/config.toml, **/.mcp.json": Claude resolves such patterns relative to the cwd, now /home/lead/session, so they plausibly do not cover ~/repos (not verified).
- M2 "starts in the empty /home/lead/session": it is 0700 lead:lead (lead.nix:139), so it is empty only until the lead writes there.
- M4 ".runs through _runs_dir_fd (refuses a symlink)": the fd is closed at once (worker_result.py:56) and the path is resolved again (57, 61).
- M3 probe "unshare -r curl gets no egress": passes also when unshare fails (vm-lead-probe.sh:73).

Blockers
--------

None.

Major
-----

**M1. lead.nix:84,139,231-253: start folder and deny patterns leave persistence open with Edit/Write only.**
The cwd is now /home/lead/session, lead-writable. Claude loads at start, with no prompt: CLAUDE.md and CLAUDE.local.md in the cwd and its parents (also /home/lead/CLAUDE.md), and .claude/skills, agents, commands in the cwd. No deny matches them. In acceptEdits mode a Write in the cwd needs no prompt. Also: the ** rules are cwd-relative, so ~/repos/X/.git/hooks, .jj/repo/config.toml and .mcp.json are plausibly not denied now (before C6 the cwd was HOME). And ~/.bash_login is not denied; lead-claude runs bash -l (84), which reads it when ~/.bash_profile is absent (plausible on NixOS).
Attack (lead steered by a patch, acceptEdits or one approved Write):
1. Write /home/lead/session/CLAUDE.md with a fake user rule, or .claude/skills/x/SKILL.md with allowed-tools Bash.
2. No deny matches. Each later lead session loads it: persistent injection.
3. Or Write ~/.bash_login: code runs as lead at each lead-claude start, no prompt (for example set CLAUDE_CONFIG_DIR, start a background job).
Fix: tmpfiles d /home/lead/session 0755 root root. Deny ~/CLAUDE.md, ~/CLAUDE.local.md, ~/.bash_login, ~/.bash_logout. Anchor repo rules: Edit(~/repos/**/.git/**), Edit(~/repos/**/.jj/repo/config.toml), Edit(~/**/.mcp.json), Edit(~/**/.claude/**). Probe real Writes as lead.

Minor
-----

- **m1, worker_result.py:56-61:** fd closed, path resolved again. agent swaps /work/.runs for a symlink between 57 and 61; then 68-92 create worker-result-HEX with fixed files in any lead dir. Integrity/DoS only. Fix: use the _runs_dir_fd fd as parent_fd.
- **m2, lead.nix:205; rex_claude.py:94; worker_result.py:153-162:** judge-writable PATH dir first, user settings and ~/.bashrc loaded; no check of state planted while C5 M1 was open. Fix: audit judge home once; drop ~/.npm-global/bin from judge PATH; absolute mkdir and python3; publish as judge refuses paths outside RESULT_DIR/judge-NAME/result.md even with no env.
- **m3, agent-tools.nix:62-84:** /opt is not declared (tmpfiles d /opt 0755 root root) and also holds orbstack-guest, sourced by /etc/profile (orbstack.nix:10,14). Probe the full tree modes.
- **m4, vm-lead-probe.sh:73,99:** userns probe must first see unshare -r true work; /opt probe checks one file.
- **m5, lead_import.py SENSITIVE:** add top-level SKILL.md, hooks/*, .vscode/*, .pre-commit-config.yaml.

Checked and OK
--------------

- Export: no path call follows a link after mkdtemp; symlink swap gives ELOOP or the 481 error; dir swap gives EPERM, the 481 error, or files inside /work only; rmtree is fd-based.
- publish: O_NOFOLLOW dir fd, O_EXCL temp, replace by dir fd; links are replaced, not followed; pane mkdir fails on an existing dir; read_result refuses links and nlink > 1.
- Judge launch: shlex quoting OK; result name regex; env pin in argv; absolute claude; strict MCP; only Read, Grep, Glob and publish allowed in print mode.
- nft: catch-all after role chains; roles never reach the nixbld accept; no subuid, so userns keeps the caller kuid; inet covers IPv6; root and system users keep egress.
- /opt/claude-code: root install, go-w, autoupdater off; lead PATH has no ~/.npm-global/bin.
- Managed: allowManagedHooksOnly, allowedMcpServers [], bypass disabled.
- lead-import pin, -z paths, control chars removed; signer log bounded.

VERDICT: PASS
