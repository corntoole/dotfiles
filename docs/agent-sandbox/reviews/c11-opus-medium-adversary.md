# Worker result

## Status
ready for review

## Changes
Adversary review C11 of agent-sandbox (dotfiles e924bd9d, skills 5a80a6c2). No files changed.

## Checks or blockers
VERDICT: PASS
MAC-PATH: NONE FOUND

C11 closes C10 B1 and most of M1. No blocker; lead-import only fetches signed commits to refs/remotes/lead/*, and the user must merge. But the SENSITIVE marking has 3 bypasses (M3), and two lead-writable repo paths still run lead code in later sessions (M1, M2).

C10 findings re-check
---------------------

| Id | Status | Evidence | Still open |
|---|---|---|---|
| B1 | FIXED | lead.nix:461-463,491-495; lead-home-setup.py:430-483 | Kept lead text (known); m3 |
| M1 | PARTLY FIXED | lead-home-setup.py:360-425; lead.nix:132,475-486 | M1, M2 |
| M2 | PARTLY FIXED | lead_import.py:370-455 | M3 |
| m1 | FIXED | lead-write-guard.py:31-86 | None |
| m2 | FIXED | lead-write-guard.py:35,45-48,104 | None |
| m3 | FIXED | lead-home-setup.py:534-555,505-516 | None |
| m4 | FIXED | plan 10.27 S6 (not re-read) | None |
| m5 | PARTLY FIXED | vm-lead-env-probe.sh:128,164-169 | m2 |
| m6 | FIXED | lead_import.py:113-114 | m4 |
| m7 | FIXED | vm-lead-env-probe.sh:189 | None |

Plan 10.27-10.28 claims
-----------------------

- S2 (repo jj config quarantined, kept folders load no lead code): false for a linked repo or linked .jj (M2).
- S4 (marks paths below any link): lexical, case-sensitive, tips only (M3).
- S6 (PASS only when no marker): .pth, jj fix and statusLine markers cannot fire in that run (m2).
- Open item .git/config: larger than written; no-prompt code run in later sessions (M1).
- 10.28 item 1: supported (lead-home-setup.py:78-83,582-593).

Blockers
--------

None.

Major
-----

**M1. .git/config and .git/info/attributes run lead code later with no prompt (lead-home-setup.py:36,404-407; lead.nix:110-121).** Only hooks move; pins cover fsmonitor, hooksPath, pager. Attack: 1. One approved Bash call sets filter.x.clean and diff.external to ~/tmp/x.sh in ~/repos/R/.git/config and "* filter=x diff=x" in .git/info/attributes (not in the tree, not exported). 2. Next start does not touch them. 3. The model runs git status or git diff (read-only, no prompt; plausible, not verified live): x.sh runs as lead, plants again, edits files before a commit. Fix: at start, root keeps only allowlisted .git/config keys (core basics, remote.*, branch.*, extensions.*; no include), quarantines info/attributes and config.worktree; pin core.attributesFile=/dev/null, empty diff.external, unset GIT_EXTERNAL_DIFF. Probe it.

**M2. A linked repo skips the jj cleanup (lead-home-setup.py:340-346,385-415).** open_sub returns None for a link or file; no message. Attack: mv ~/repos/R ~/tmp/R; ln -s ../tmp/R ~/repos/R; write ~/tmp/R/.jj/repo/config.toml with fix.tools or signing.backends.ssh.program (or .jj as a link, or .jj/repo as a file as in a secondary workspace). It stays and beats JJ_CONFIG; later jj commit or vm_workspace jj calls run it. Fix: quarantine any ~/repos/R, R/.jj, R/.jj/repo, R/.git that is not a real folder; also .jj/workspace-config.toml; probe it.

**M3. lead-import link marking bypasses (lead_import.py:354-361,419-451).** Not a MAC-PATH (the user merges), but SENSITIVE shows 0. a. Case: import N adds .claude -> CFG; N+1 adds cfg/settings.json; exact compare misses it, APFS ignores case. b. Dot-dot: tip has sub/l -> deep/x/y and .claude -> sub/l/../cfg; normpath gives sub/cfg, real target is sub/deep/x/cfg; N+1 adds sub/deep/x/cfg/settings.json. c. Tips only: N adds .claude -> cfg on branch a (merged to main); N+1 sends branch b without the link plus cfg/settings.json. Fix: follow links per component before dot-dot, compare with _path_forms, take links from tips and all local and lead refs; add tests.

Minor
-----

- **m1, lead_import.py:584:** only 50 hits print, no hidden-count line; 60 .agents files hide .claude/settings.json. Fix: print all or a count line.
- **m2, vm-lead-env-probe.sh:139-169:** Bash calls are refused and -p has no status line, so 3 marker checks prove nothing. Fix: run python3 -s -E and jj fix as lead after cleanup.
- **m3, lead-home-setup.py:55-58 (plausible, not verified):** lead can put an attacker OAuth token or primaryApiKey in .credentials.json or .claude.json; later sessions send text to that account. Fix: root restores a root-only copy.
- **m4, lead_import.py:95-97:** scripts of other skills (for example memo/scripts) are not SENSITIVE. Fix: mark the whole skills repo.
- **m5, lead-home-setup.py:49-50:** ~/.ssh/config (ProxyCommand) is kept. Fix: quarantine it.
- **m6, lead-home-setup.py:170-177:** quarantine has no size limit; disk fill DoS.

Checked and OK
--------------

- Publish rule: lead refused (worker_result.py:130-135,185), judge pinned to result.md (198-202).
- Root cleanup: dir fds, O_NOFOLLOW, rename only; links moved; placeholders checked (235-251); fail closed (lead.nix:265-268); pkill first.
- lead-claude env -i, setpriv, root cwd; escaped stderr.
- lead_import: pinned key, seq, sha256, fsck, signatures, ref pattern, limits, clean().
- Write guard: all path keys, fails closed.

VERDICT: PASS
