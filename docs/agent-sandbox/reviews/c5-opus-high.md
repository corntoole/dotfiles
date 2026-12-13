VERDICT: FAIL

C5 closes most C4 findings: signer, private outbox, store-installed Mac tools, judge uid and hardened log read are sound. One new blocker: in vm-lead mode, export stages in /work and then calls chmod and rename by path, which agent can swap. With no lead injection, agent can then make lead chmod its home and Claude credentials to 0755. Three major gaps remain: judge publish writes any judge path, managed denies leave config files open, subuid namespaces can possibly bypass nft.

C4 findings re-check
--------------------

| Id | Status | Evidence | Still open |
|---|---|---|---|
| B1 | PARTLY FIXED | home.nix:8-18,32 store tools; lead_seed.py:30 append; lead_import.py:71-77 sensitive list | home.nix:59-68 links stay out-of-store (user choice). Only a doc rule (separate jj workspace) protects them. Sensitive list has bypasses (m1). This residual is not in 10.11 limits. |
| M1 | FIXED as scoped | key owned by lead-signer (lead-transfer.nix:98-127); outbox in lead home, orb cat (lead_import.py:114-147); sandbox.py:186-200 O_NOFOLLOW, S_ISREG, nlink, st_dev | The same class is open again: B1, M4 |
| M2 | PARTLY FIXED | judge uid, 2nd login server, port 3130, dirs (lead.nix:87-154) | agent is still logged in (probe 44/45). api.anthropic.com is in agentHosts (egress.nix:12). Cross-judge forgery (M1). |
| M3 | PARTLY FIXED | managed CLAUDE.md, /etc skill, allowManagedHooksOnly, Edit denies (lead.nix:185-213); collect sensitive | M2 below |
| M4 | FIXED (works) | vm_workspace.py:450-459 | It adds B1 |
| M5 | ACCEPTED LIMIT, larger than written | plan 10.11 | npm in leadHosts (egress.nix:30); api.anthropic.com accepts any API key; M3 |
| M6 | PARTLY FIXED | lead TMPDIR (lead.nix:122,168) | judge has no TMPDIR (m3) |
| m1 | FIXED | named branches, stdin, bounded read (lead_seed.py:37-85, lead_clone.py:32-41) | none |
| m2 | FIXED | update-ref --stdin transaction (lead_import.py:268-276) | none |
| m3 | FIXED | check_repo_dir (lead_export.py:114-119) | safe.bareRepository not set (low) |
| m4 | FIXED | recorded session id (sandbox.py:132-165) | none |
| m5 | FIXED (skill) | REX_AUTOSTART=false (sandbox.py:85-93), probe | direct lead rex calls (m6) |
| m6 | ACCEPTED LIMIT | 10.11 | agent account server socket not checked |
| m7 | FIXED | lead.nix:75-79 | none |
| m8 | ACCEPTED LIMIT | 10.11 | full judge prompt is in argv (rex_claude.py:84) |
| m9 | FIXED | 10.11 limits | see the last section |
| Probe gaps | PARTLY FIXED | first_pid; run0, gateway, IPv6, autostart probed | real launch env, export race, listener/orbstack-run assertions missing (m7) |

Blockers
--------

**B1. vm_workspace.py:450-470: agent swaps the export staging dir, and lead chmods any lead path to 0755.**
Line 464 `os.chmod(staging, 0o755)` follows symlinks. Line 469 renames by path. The comment at 451-453 says that a swap stays inside /work; that is false.
Attack (agent only):
1. Agent polls /work for `.rex-team-staging-*`. The lead runs `export`, which lead-CLAUDE.md:43 prescribes.
2. About 50 ms later, agent runs `mv S S.real; ln -s /home/lead S`. The copy continues through the held fds, so the lead sees no error.
3. Line 464 runs chmod 0755 on /home/lead. Line 469 moves the symlink to /work/NAME. Agent then puts S.real back.
4. Agent reads ~/repos (full history). On the next two exports it uses the targets ~/.claude and ~/.claude/.credentials.json. Then it pushes the Claude token to GitHub.
Fix: keep an O_NOFOLLOW fd of the staging dir from mkdtemp and check st_ino. Use fchmod. Rename with src_dir_fd/dst_dir_fd and check the dest inode. Use no path calls on /work. Add a test that swaps the dir in `_before_rename`. Reset home and ~/.claude to 0700 at boot.

Major
-----

**M1. worker_result.py:128-149, rex_claude.py:32,79-87: judge publish writes any path that judge can write.**
The allow rule is a `publish:*` prefix, argparse takes the last `--result`, and panes start with `bash -lc`.
Attack (one judge steered by review material):
- `--result /home/judge/.bash_profile` with the attacker line in `--changes`. Each later judge pane runs it. Then the judge token and /var/lib/rex-review leave through api.anthropic.com with an attacker API key.
- `--result /home/judge/.claude/CLAUDE.md`: persistent injection into all later judges.
- `--result /var/lib/rex-judge/judge-OTHER/result.md`: a forged verdict that `wait` accepts.
Fix: publish refuses any path other than RESULT_DIR/judge-NAME/result.md, with an fd walk, O_NOFOLLOW and the caller as owner. Take the path from env, not argv. Start judge panes with `--noprofile --norc`, or make the judge dotfiles root-owned. Use a per-run uid to isolate judges.

**M2. lead.nix:196-213, 70, 166: managed denies and the wrapper leave persistence open without Bash.**
These paths are not denied: ~/.claude.json (user mcpServers start with no prompt and bypass allowManagedHooksOnly), ~/.mcp.json, ~/.gitconfig, ~/.jjconfig.toml, repo .jj/repo/config.toml and .git/config, ~/.npmrc. cwd is $HOME, so in acceptEdits or auto mode these edits need no prompt (plausible, not verified). `claude` comes from lead-writable ~/.npm-global/bin, and the skill link is lead-writable.
Fix: deny these paths, start the lead in an empty dir, install claude root-owned and call it by absolute path, add managed allowedMcpServers [], and make the skill link a tmpfiles L+ rule.

**M3. egress.nix:3-4,185-194; lead.nix:78,90: possible subuid userns bypass (plausible, not verified).**
NixOS can give normal users subuid ranges, and newuidmap is setuid. Then `unshare --map-users=auto -r curl --noproxy "*" URL` makes sockets with kuid 100000+, which have no rule, and the chain policy is accept.
Fix: autoSubUidGidRange=false and empty subUid/subGid ranges for all three uids; nft policy drop with a uid allowlist; probe /etc/subuid and unshare.

**M4. worker_result.py:54-89: vm-lead prepare follows agent symlinks in /work/.runs.**
copyfile follows a planted `run_dir/worker_result.py` link, so lead overwrites any lead file (for example jj config) with fixed content. chmod at 68, 82 and 89 follows swaps. A race between lines 58 and 62 moves the run dir into the lead home. Impact: integrity and DoS; I found no code execution.
Fix: create the run dir and files with dir fds, O_EXCL|O_NOFOLLOW and fchmod.

Minor
-----

- **m1, lead_import.py:261-264,71-77; vm_workspace.py:50-56:** git C-quotes non-ASCII paths, so `"dot_config/...\303\251.lua"` evades the list. Atelier `.agents/skills/rex-team/scripts/*.py` does not match (`rex-team/*` is anchored). `*/.nvim.lua` and `.lazy.lua` are missing. Fix: use `-z` with quotePath=false and add the patterns.
- **m2, lead_import.py:140-142,382; lead_seed.py:85:** VM stderr and lead-clone output reach the Mac terminal unfiltered (OSC 52, OSC 8), which is worse if orb run starts the lead login shell (plausible). Fix: remove control characters.
- **m3, lead.nix:176-180:** judge has no private TMPDIR. Agent can create /tmp/claude-1002 first (plausible).
- **m4, egress.nix:26-30:** npm publish and the api.anthropic.com Files API (any key) are exfiltration channels. Remove npm and document the API channel.
- **m5, lead_signer.py:86-88:** the lead-bundle log has no repo, seq or refs. Add them from the manifest.
- **m6, sandbox.py:91:** export REX_AUTOSTART=false in extraInit for lead and judge.
- **m7, vm-lead-probe.sh:** the UDP probe at :57 cannot fail. The cross-port probes cannot tell nft from squid. :56 and :61 pass with no route. :65-68 are INFO only. Not probed: real launch env, judge publish paths, export race.
- **m8:** make sure the old key line is gone from the Mac allowed_signers. Pin the fingerprint in lead-import.
- **m9, rex_claude.py:80-87:** a judge in the review dir can possibly load a project CLAUDE.md or .mcp.json from the material. Add --strict-mcp-config.
- **m10, sandbox.py:203-238:** the plan says pipe; the code reads a hardened /work log. Update the plan.

Checked and OK
--------------

- **Signer:** group socket 0660, SO_PEERCRED, namespaces, size, header, timeout, no network or caps, key 0600, keygen order fails closed.
- **lead-ssh-keygen:** cannot reach the key or other namespaces.
- **lead-export:** only below ~/repos, private outbox.
- **lead-import:** fixed orb cat path, limits, signature, seq, sha256, bundle verify, fsck, hooks off, atomic refs, strict ref regex.
- **Seed and clone:** branch check, sha256 match, bounded read, nothing in /work.
- **Judge access:** agent cannot reach judge sockets or dirs. Results are 0640 through group lead. read_result refuses links. judge_pane quoting is correct.
- **vm_run:** cwd check, shlex, O_EXCL log, hardened read.
- **collect:** fd walk.
- **Egress:** inet, own port per uid, squid ACLs, SNI check, no IP literals, nscd off.
- **Policy files:** /etc paths come from the store.

Plan 10.11 claims not supported
-------------------------------

- "Each Bash command needs user approval": not in auto mode, and the open files need no Bash (M2).
- "Judges cannot write results the lead trusts": they can (M1).
- The lead egress limit is understated (M3, m4).
- "root-owned skill": the link and the claude binary are lead-writable (M2).
- 10.10 C5e: export staging is not safe (B1), and vm_run uses no pipe (m10).
- The IPv6, host gateway and per-port probes are weak (m7).
- The B1 residual is not in the limits list.
