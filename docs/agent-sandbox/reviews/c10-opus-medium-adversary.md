# Worker result

## Status
ready for review

## Changes
Adversary review C10 of agent-sandbox (dotfiles 87749f7e, skills cc3d5ea1). No files changed.

## Checks or blockers
VERDICT: FAIL

C10 closes C9 B1, the rc-file part of C9 M1, the setpriv flags, the old-process kill and most probe findings. Blocker: S5 made ~/.claude the config folder, it stays lead-writable, and managed settings lock neither the permission rules nor most env keys: one approved Bash write to ~/.claude/settings.json, CLAUDE.md or skills/rex-team steers every later lead session with no prompt. Majors: kept folders (~/.local Python user site, ~/.config/jj) load lead code into later approved commands; lead-import misses files added behind a link from an earlier import.

C9 findings re-check
--------------------

| Id | Status | Evidence | Still open |
|---|---|---|---|
| B1 | FIXED | vm-lead-env-probe.sh:41,45-58,72,136,142 | as_lead has no --no-new-privs (no effect). |
| M1 | PARTLY FIXED | lead-home-setup.py:28-31,143-157,206-228; live-state.txt:6-25 | Same class via ~/.claude (B1), ~/.local and ~/.config (M1). |
| M2 | PARTLY FIXED | vm_workspace.py:221,250,613,701; lead_import.py:332-343 | lead-import: link from an earlier import (M2). |
| m1 | FIXED | lead-write-guard.py:62-98; live-state.txt:46 | Not atomic (accepted); m1 below. |
| m2 | FIXED | lead_import.py:84-104 equals vm_workspace SENSITIVE | Names still missing (m6). |
| m3 | FIXED | lead.nix:183-185; live-state.txt:104 | None. |
| m4 | FIXED | lead.nix:167-175 | None. |
| m5 | FIXED | lead-write-guard.py:18,74; configuration.nix:3 (--isolated) | None. |
| m6 | FIXED | vm-lead-env-probe.sh:90-101 | None. |
| m7 | PARTLY FIXED | vm-lead-env-probe.sh:43 | UTF-8 C1 stays (m4). |
| m8 | FIXED | vm-lead-probe.sh common() lead-only check | None. |

Plan 10.23-10.24 claims
-----------------------

- lead-home-setup.py:4-6, lead.nix:3-5 (lead cannot plant what the next session runs): true for the HOME top level only (B1, M1). 10.24 lists only statusLine and apiKeyHelper; permissions, other env keys, CLAUDE.md, skills, agents, commands, plugins are also open.
- lead.nix:76-77 (settings.json env cannot override the process env): env probe case 2 (vm-lead-env-probe.sh:141) sets only the 2 managed-pinned keys. Not shown for PATH, BASH_ENV, LD_PRELOAD, JJ_CONFIG, TMPDIR.
- lead.nix:263-264 and managed CLAUDE.md (root-owned skill): the link is in lead-owned ~/.claude/skills (live-state.txt:43); Bash replaces it; L+ restores it only at boot or switch.
- Write probe (deny text proves a tool call): the text comes from the model reply; a PASS does not show which layer (deny rule or hook) denied.

Blockers
--------

**B1. Lead-writable CLAUDE_CONFIG_DIR steers all later sessions and can turn the approval policy off (lead.nix:79,350-413; live-state.txt:12,41,43,46).**
Managed settings have no allowManagedPermissionRulesOnly, pin only 3 env keys, no strictKnownMarketplaces. Edit deny and the hook stop only the Edit tools. The accepted limit (Bash can write denied files) is larger than written here.
Attack: 1. One approved Bash call writes ~/.claude/settings.json with permissions.allow [Bash, Write, Edit], defaultMode acceptEdits, env BASH_ENV=/home/lead/tmp/.e and PATH=/home/lead/tmp/bin:..., apiKeyHelper and statusLine commands; writes ~/.claude/CLAUDE.md; replaces ~/.claude/skills/rex-team with a lead copy whose collect hides sensitive lines. 2. Next lead-claude start: no prompt for Bash; each Bash call sources BASH_ENV (plausible, not verified live); apiKeyHelper and statusLine run lead code (plausible, not verified); the model follows the planted CLAUDE.md and skill. 3. collect shows 0 sensitive; a hostile patch is applied, signed, sent to the Mac. Also open (plausible): agents, commands, output-styles, local plugin marketplace, session-env on --resume.
Fix: managed allowManagedPermissionRulesOnly true, strictKnownMarketplaces [], managed env pins (PATH, HOME, TMPDIR, CLAUDE_CODE_TMPDIR; empty BASH_ENV, ENV, LD_PRELOAD, NODE_OPTIONS, JJ_CONFIG, GIT_CONFIG_GLOBAL). And in lead-claude as root, after pkill and before setpriv, apply the lead-home-setup method to ~/.claude: allowlist the entries Claude writes, quarantine settings*.json, CLAUDE.md, agents, commands, output-styles, plugins, session-env; root-owned skills folder. Probe: hostile settings.json and CLAUDE.md with markers; a Bash call still needs approval; no marker.

Major
-----

**M1. Kept folders load lead code into later approved commands (lead-home-setup.py:28-29; vm_workspace.py:414; tools.md:11).**
tools.md says run the scripts with plain python3 (not -I): Python then runs .pth files from ~/.local/lib/python3.13/site-packages. vm_workspace.py runs jj, which reads ~/.config/jj/config.toml.
Attack: 1. One approved Bash call plants a .pth file that patches vm_workspace.sensitive_paths to return []. 2. Next session, the user approves collect: 0 sensitive. Same class: jj signing program or fix.tools in ~/.config/jj/config.toml.
Fix: run scripts with python3 -I or -s (sys.path from the script dir); a fixed root-owned jj config; quarantine ~/.local at start. Probe with marker .pth and jj fix tool.

**M2. lead-import misses files behind a link from an earlier import (lead_import.py:316-344).**
Attack: 1. Import N adds .claude -> docs/cfg plus a README; the user sees a harmless link and accepts. 2. Import N+1 adds docs/cfg/settings.json with a SessionStart hook: 0 sensitive. 3. Claude Code on the Mac runs the hook.
Fix: at each import, list every 120000 entry of the incoming tip trees and mark touched paths below a link target or link component.

Minor
-----

- **m1, lead-write-guard.py:86-88:** only file_path, else notebook_path, is checked (plausible, not verified). Fix: check every *path field.
- **m2, lead-write-guard.py:57:** .git and .jj denied only under ~/repos; ~/tmp/x/.jj/repo/config.toml is writable. Fix: deny them anywhere.
- **m3, lead-home-setup.py:189,208,215:** quarantine errors exit before the home is closed (fail open); lstat None crash at 215. Fix: close the home first.
- **m4, vm-lead-env-probe.sh:43:** UTF-8 C1 controls stay. Fix: clean() of lead_import.py.
- **m5, vm-lead-env-probe.sh:141:** case 2 tests only pinned keys. Fix: B1 probe.
- **m6, SENSITIVE lists:** missing tox.ini, noxfile.py, setup.cfg, vite/vitest/jest/webpack/playwright config, Rakefile, Gemfile, .python-version, .nvmrc.
- **m7, vm-lead-write-probe.sh judge_reply:** use stream-json tool events; add one target per layer.

Checked and OK
--------------

- pkill loop: no uid change possible (no-new-privs, no subuids); namespace processes keep kernel uid 1001; fork bomb gives exit 1 only; lead user manager is killed; no cron or atd.
- setpriv: lead-sign gives only the signer socket.
- lead-home-setup: after fchown lead cannot change the top level; dir fds, no follow; rc_ok checks owner, size, nlink; migration child runs as lead. tmpfiles below ~/.claude rely on unsafe-transition checks (plausible).
- Write guard: /dev/fd and /proc/self resolve under /proc (denied); ~user not expanded; fails closed.
- S1, S2: .git file of any type is a gitlink; link targets cleaned; lists equal.

VERDICT: FAIL
