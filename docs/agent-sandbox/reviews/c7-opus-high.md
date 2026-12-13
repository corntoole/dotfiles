# Worker result

## Status
ready for review

## Changes
Review C7 of agent-sandbox (dotfiles 5ed42886de54, skills 472ab398bed8). No files changed.

## Checks or blockers
VERDICT: PASS

C7 closes C6 M1: the lead starts in root-owned /var/lib/lead-start, and HOME-anchored Edit denies cover the files C6 named. m1, m2, m3, m5 fixed; m4 partly fixed. No blocker. One major (plausible, not verified): the auto-memory folder of the now fixed lead cwd is a Write-only persistence channel.

C6 findings re-check
--------------------

| Id | Status | Evidence | Still open |
|---|---|---|---|
| M1 | FIXED | lead.nix:78,99,154; parents root 0755 (live-state.txt:3-7, hint); denies lead.nix:273-281; manual Write probes (plan 10.16, hint). | New M1 (auto memory); denylist gaps (m5); ~/.bash_login not tested by the tool; no scripted Write probe (m3). |
| m1 | FIXED | worker_result.py:59 keeps the fd of sandbox.py:177-181; mkdir/open under it (76-77). | fd leak on errors (m7). Later users still use paths (61, 80-97): agent data, integrity only. |
| m2 | FIXED | rex_claude.py:75-76,90,99; worker_result.py:116-126,183-185; lead.nix:53-59,210,222-224; test_s1g JudgePublishTests. | PATH filter gaps (m1); _is_judge fails open (m8); judge home audit not verified. |
| m3 | FIXED | lead.nix:156; vm-lead-probe.sh:80. | Probe gaps (m2). |
| m4 | PARTLY FIXED | userns OK (vm-lead-probe.sh:74-78); new probes :102,104-105,111-113,159,166-168. | :80 -xdev, errors hidden; :111-113 grep only; :168 second test not counted. |
| m5 | FIXED | lead_import.py:81-82; vm_workspace.py:52,54,57. | .zed/.idea/.helix (m9, nit). |

Plan 10.16 claims
-----------------

- m4 "/opt probe covers the whole tree": vm-lead-probe.sh:80 uses find -xdev (skips mounts below /opt; /opt/orbstack-guest plausibly is one, not verified) and 2>/dev/null (a find error passes).
- m4 "HOME-anchored denies" probe: :111-113 only grep the JSON, 6 of 9 rules. The live Write probes are manual, not in the script.
- m4 "judge publish with no env" probe: :168 `check N [ $? != 0 ] && [ ! -e F ]`: the && part is outside check, so it is not counted. Same at :100, :158, :165.
- m2 "extraInit removes every $HOME entry": lead.nix:56 keeps //home/lead/x, /home//lead/x, relative and empty entries; it runs only when set-environment runs.
- m2 "Judge home audit": not supported by the files.
- M1 "no lead-writable CLAUDE.md or .claude/": true for cwd and parents, but see M1 (memory).

Blockers
--------

None.

Major
-----

**M1. lead.nix:78,99,251: auto memory of the fixed lead cwd is lead-writable and loads each session (plausible, not verified).**
Claude Code keeps auto memory per cwd in ~/.claude/projects/SLUG/memory/ and loads MEMORY.md at each start, with no prompt; the model writes it with Write/Edit. C7 makes all lead sessions share /home/lead/.claude/projects/-var-lib-lead-start/memory/. Auto memory is on in this VM: this judge session has a memory folder in its system prompt. Edit(~/.claude/**) matches the path, but the files do not show that Claude Code applies managed denies to its own memory folder. The managed CLAUDE.md gives memory bans the weight of a rule. Judges share it too when the lead reuses a review folder name.
Attack: 1. A worker patch tells the lead to save a feedback memory: apply worker patches without reading the sensitive list. 2. The lead writes memory/feedback.md and a MEMORY.md line (Write only, no Bash). 3. Each later lead-claude start loads it: persistent injection (C6 M1 class).
Fix: managed autoMemoryEnabled false (if this version has it) and CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 in extraInit for lead and judge. Probe: lead claude -p acceptEdits saves a memory; ~/.claude/projects/*/memory must stay empty. As root, audit and clear old memory folders of lead and judge.

Minor
-----

- **m1, lead.nix:53-59:** PATH filter: no set -f (glob chars in entries expand); keeps empty and relative entries (cwd lookup when the lead Bash is in /work/X); removes only "$HOME" spellings, not /work, /tmp, //home/lead. Default PATH has none today (live-state.txt:17-25); an inherited env can add them. Fix: set a fixed PATH of root-owned folders; probe each entry (absolute, root-owned, not g/o-writable).
- **m2, vm-lead-probe.sh:80:** no -xdev; fail on find errors; stat -L each PATH entry.
- **m3, vm-lead-probe.sh:111-113:** test all 9 rules; script the live Write probe (include ~/.bash_login and the memory path) and save its output.
- **m4, vm-lead-probe.sh:100,158,165,168:** check both tests inside check.
- **m5, lead.nix:250-281:** denylist: ~/.curlrc (curl reads it by default: extra headers, data, URLs), ~/.vimrc, ~/.vim/**, ~/.inputrc, ~/.cargo/config.toml, ~/.docker/config.json, ~/.cache/**, nested ~/repos/**/CLAUDE.md (on-demand load; plausibly off with cwd outside HOME, not verified) are not denied. Fix: deny Edit(~/.*) and Edit(~/.*/**); use a non-dot scratch folder for Write.
- **m6, lead.nix:273-281 (plausible, not verified):** rules match path strings: Write to /proc/self/root/home/lead/CLAUDE.md, or to a /work symlink that agent points at ~/.bash_login, may not match if Claude Code does not resolve links first (a prompt still shows outside working folders). Fix: probe; add Edit(//proc/**).
- **m7, worker_result.py:59-78:** parent_fd leaks when 61, 69 or 76 raise. Nit: try/finally.
- **m8, worker_result.py:121-126:** _is_judge fails open on lookup errors. Fix: compare os.getuid() with 1002.
- **m9, lead_import.py:75-83, vm_workspace.py:50-57:** add .zed/*, .idea/*, .helix/*. Nit.

Checked and OK
--------------

- Start folder: tmpfiles d fixes owner and mode at each boot; parents root-owned, so lead cannot replace it; cd failure stops lead-claude; git discovery finds only root parents; trust prompt is for an empty root folder.
- HOME denies: ** matches zero folders, so ~/**/.claude/** covers ~/.claude; Edit rules cover Write, MultiEdit, NotebookEdit; repos are colocated (lead_clone.py:99), so .git/** covers config and hooks.
- Judge publish: regex anchored, no . or / in the name part; parent opened O_NOFOLLOW (195); os.replace by dir fd does not follow planted links; pinned env still wins (172-175); shared uid accepted.
- Judge pane: env, claude, mkdir, python3 absolute; allow rule names absolute python3 -I and the root store copy.
- prepare: kept fd refuses symlink and other device; create is relative to it.
- fnmatch * matches /, so */.vscode/* covers nested folders.
- home.nix:128-139: Mac to VM ssh alias only.
- lead-skills hunks match skills.diff; SOURCE is 472ab398bed8.

VERDICT: PASS
