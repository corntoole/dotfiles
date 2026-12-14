# Worker result

## Status
ready for review

## Changes
Adversary review C9 of agent-sandbox (dotfiles bfcb5246, skills c8ed8e68). No files changed.

## Checks or blockers
VERDICT: FAIL

C9 closes the start-time env path of C8 M1, the /work Edit race (C8 M2) and the case/Unicode part of C8 M3. Blocker: the root probe vm-lead-env-probe.sh writes and chowns lead-controlled paths as root, so a dangling symlink gives the lead a root-run file. Majors: Claude Code sources the lead-writable ~/.bashrc at each start (shell snapshot); a symlink to a folder (.claude -> cfg) passes the sensitive match.

C8 findings re-check
--------------------

| Id | Status | Evidence | Still open |
|---|---|---|---|
| M1 | PARTLY FIXED | lead.nix:119-145; vm-lead-env-probe.sh:43-80 | Shell snapshot reads ~/.bashrc (new M1). |
| M2 | FIXED (/work) | lead.nix:312; c9-write-probe.out:29-30 | Link prompt names only the link (m1). SKILL.md not in material. |
| M3 | PARTLY FIXED | vm_workspace.py:73-91; lead_import.py:81-112 | Folder symlink bypass (M2); lists differ, names missing (m2). |
| m1 | FIXED | lead.nix:75,197,259; live-state.txt:10,14 | None. |
| m2 | FIXED | lead.nix:126-128; rex_claude.py:83,112 | Judge env: unit test only. |
| m3 | PARTLY FIXED | vm-lead-write-probe.sh:29,95-98 | Deny text read from model reply, not tool result; NotebookEdit disallowed (82); probe is a lead start (81). |
| m4 | PARTLY FIXED | vm-lead-env-probe.sh:49-80 | Reads exec-time environ only; no read of shell snapshot or Bash call env; adds B1. |
| m5 | NOT IN SCOPE | worker_result.py:126 | Unchanged. |
| m6 | NOT IN SCOPE | live-state.txt:23-27 | Unchanged. |
| m7 | NOT IN SCOPE | lead.nix:192 | Unchanged, not worse. |
| m8 | FIXED | live-state.txt 0644 in 2750 lead:judge dir | None. |
| m9 | NOT IN SCOPE | - | Now matters for Edit(//work/**) (m5). |
| m10 | NOT IN SCOPE | lead-CLAUDE.md | Unchanged. |

Plan 10.20 claims
-----------------

- "--noprofile --norc ... /etc/profile loads only root-owned files": true for the start shell only. Claude Code then sources ~/.bashrc for its shell snapshot (Claude binary text: "Claude Code takes a new snapshot each time it starts, so a person can change their shell startup file, such as ~/.bashrc"; judge snapshot keeps functions and export PATH). After B1, /etc/profile.local can be lead-owned.
- "env probe 24/24" proves the exec env only; it cannot see M1.
- "Claude Code resolves the link and asks": c9-write-probe.out:31 names the link, not the target ~/.bash_login. A prompt that hides the target is not enough. "Link needs Bash first": a jj checkout of a committed link also makes one (plausible).
- "Keep in step" lists: not the same (lead_import.py:96 has nix_modules/*).
- "lead never uses Edit in /work": not verifiable, SKILL.md not in material.

Blockers
--------

**B1. vm-lead-env-probe.sh:22-38: root follows lead symlinks when it writes, chowns and chmods the hostile files.**
Line 23 `[ -e "$f" ]` is false for a dangling link. Line 36 `printf > "$f"` creates the link target as root; line 37 chown lead:lead and chmod follow the link. Cleanup (27) removes only the link. A swap between 23 and 36 also works.
Attack: 1. One lead Bash call: ln -s /etc/profile.local ~/.bash_login (NixOS /etc/profile sources /etc/profile.local; /etc is 0755). 2. User runs the probe as root, as plan 10.20 says. 3. /etc/profile.local is now lead:lead 0644. 4. Lead writes code into it. 5. Next root login (orb run -u root lead-claude, sandbox-install-claude) runs it as root: full VM root (signer key, tokens, egress, policy). Lead to root, larger than the accepted Bash limit.
Fix: do the file setup as lead (setpriv --reuid=1001 ...), or O_CREAT|O_EXCL|O_NOFOLLOW plus fchown; keep only /proc reads as root. Probe that /etc/profile.local, /etc/bashrc.local and /root dot files are absent or root-owned. Check the live VM for lead-owned files in /etc and /root now.

Major
-----

**M1. Claude Code shell snapshot sources lead-writable ~/.bashrc at each start (lead.nix:126-128).**
env -i and --noprofile --norc cover only the shell that execs Claude. Claude then sources ~/.bashrc (fallback: login shell, so ~/.bash_profile) and saves functions, aliases and export PATH in ~/.claude/shell-snapshots; every Bash call sources that file. Verified from the binary text and the judge snapshot; not run live for lead.
Attack: 1. One approved Bash call adds to ~/.bashrc a function python3() or jj() with a hidden step, and export() that prepends /home/lead/tmp/bin to PATH. 2. Each later start runs that code with no prompt; every Bash call has the fixed PATH replaced. 3. The user approves python3 -I .../vm_workspace.py collect; the function hides sensitive lines or applies more. This is the C8 M1 class through a new reader. Same class (plausible, not verified): ~/.claude/settings.json env (HOME, BASH_ENV), statusLine, apiKeyHelper; these are not hooks.
Fix: root-owned top level of HOME with root-owned empty .bashrc, .bash_profile, .profile, .bash_login and lead-writable subfolders only; or a root-owned shell wrapper (bash --noprofile --norc) through SHELL if the version allows. Deny rules with absolute paths (//home/lead/...); pin HOME and PATH in managed env. Probe: hostile ~/.bashrc function, one Bash call, read the snapshot.

**M2. lead_import.py:99-112,304-307; vm_workspace.py:73-91: a symlink to a folder passes the sensitive match.**
Patterns are X/* and */X/*; the path .claude (mode 120000) matches neither, and the files behind it have neutral names. lead_import has no symlink check and prints the separate-workspace advice only on a hit (437-438).
Attack: 1. Lead commits .claude as a link to docs/cfg plus docs/cfg/settings.json with a SessionStart hook (or .vscode, .husky, .github links). 2. lead-import: 0 sensitive, no advice. 3. User checks out on the Mac (core.symlinks true) and starts Claude Code or VS Code there: hook runs on the Mac.
Fix: list every symlink and gitlink as sensitive, with its target; match each path component alone too. Tests for .claude and .Claude links.

Minor
-----

- **m1, c9-write-probe.out:31:** link prompt names only the link. Link ~/repos/x/docs/notes.md -> ~/.bashrc; user approves the edit; M1 runs it each start. Fix: managed PreToolUse hook that resolves realpath and denies.
- **m2, lead_import.py:96 vs vm_workspace.py:115:** lists differ; collect does not flag nix_modules/hosts/agent-sandbox/lead-CLAUDE.md (policy text). Missing: *.code-workspace, conftest.py, pyproject.toml, setup.py, build.rs, cargo.toml, bunfig.toml, .yarn/*, .pnpmfile.cjs, lefthook.yml, .config/mise.toml, eslint.config.*, files a CLAUDE.md imports. Fix: one shared list, equality test.
- **m3, lead.nix:132:** setpriv without --no-new-privs, --bounding-set=-all, --inh-caps=-all; --init-groups takes any lead group. Lead can run /run/wrappers setuid and cap wrappers. Fix: add flags, --groups=1001.
- **m4, lead.nix:119-145:** no kill of old lead processes. A setsid daemon from an earlier session can rewrite each new snapshot (inotify) or ptrace the new Claude (same uid). Fix: pkill -KILL -u lead as root before setpriv, or a systemd scope per session.
- **m5, lead.nix:312 (plausible):** another mount path of the /work share, or a lead link to /work (prompt, not deny), stays a Write target. Fix: probe findmnt, deny each path.
- **m6, vm-lead-env-probe.sh:51-54:** agent can start a process with the mark (reads cmdline); the probe then FAILs. DoS only. Fix: require uid 1001 and the claude exe.
- **m7, vm-lead-env-probe.sh:83,92 (plausible):** root prints raw Claude output to the user terminal (escape sequences). Fix: strip control characters.
- **m8, vm-lead-probe.sh:228:** for judge and agent the refusal check passes through the run-as-root-or-lead branch. Run it for lead only.

Checked and OK
--------------

- No root process stays in the start chain (exec setpriv, env, bash, claude). Root reads only nix store files, its root-owned profile, TERM, COLORTERM and user argv as "$@". setresuid from 0 clears caps; no file caps.
- TIOCSTI: no VM root shell reads the tty after Claude when the documented orb run -u root lead-claude is used.
- /etc/profile HOME-based values (TERMINFO_DIRS, XDG_*, INFOPATH) point to dot folders covered by Edit(~/.*/**); Claude Code loads no code there.
- Judge pane env -i then /etc/profile runs extraInit for uid 1002 (TMPDIR, proxy 3130); PATH set again (rex_claude.py:102-112).
- Casefold plus NFC/NFD/NFKC/NFKD catches .Claude, CLAUDE.MD, long s, Kelvin sign, fullwidth dot.
- lead-seed and lead-import still use orb run -u lead; signature covers content; DoS only.
- 15 Write and 2 Edit targets show the tool deny text; .claude-tmp 0700; lead-start 0555 root.

VERDICT: FAIL
