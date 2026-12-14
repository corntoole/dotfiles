#!/usr/bin/env bash
# Live environment probe for lead-claude (review C8 M1, m2, m4; plan 10.20).
# Run as ROOT in agent-sandbox, the same way the user starts the lead:
#   orb run -m agent-sandbox -u root bash /root/vm-lead-env-probe.sh
# (install a root-owned copy first; check the hash).
# Root only reads /proc; lead files are made and removed as lead.
# lead-claude (C10 S4) kills EVERY lead process before it starts: close the
# lead session first; this probe ends it.
# C10 S5: the lead home is root:lead 0750 and the 7 rc files are root-owned
# and empty, so lead cannot plant ~/.bashrc and the like: the probe checks
# that lead cannot create or replace them. It starts lead-claude as root with
# a hostile environment, then reads the uid, env and cwd of the live Claude
# process from /proc (not from the model). Case 2: a hostile lead-owned
# ~/.claude/settings.json sets env.CLAUDE_CODE_SHELL and env.SHELL to a lead
# script that touches a marker; a Bash tool call must not run it (the shell
# is pinned). It never runs a lead file as root: no BASH_ENV or ENV is passed
# to the root part. It removes only the files that it made. Uses two short
# haiku calls of the lead quota.
set -u
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 2; }
pass=0 fail=0
ok()  { pass=$((pass+1)); printf 'PASS %s\n' "$1"; }
bad() { fail=$((fail+1)); printf 'FAIL %s\n' "$1"; }
info() { printf 'INFO %s\n' "$*"; }

H=/home/lead
CLAUDE_EXE=/opt/claude-code/lib/node_modules/@anthropic-ai/claude-code/bin/claude.exe
FIXED_PATH=/run/wrappers/bin:/run/current-system/sw/bin:/opt/orbstack-guest/bin
hostile=("$H/.bash_profile" "$H/.bashrc" "$H/.profile" "$H/.bash_login" "$H/.zshrc" "$H/.zprofile" "$H/.zshenv")
settings=$H/.claude/settings.json
# The name holds "bash": Claude Code may ignore a shell path without bash or
# zsh in it, and then the case would test nothing.
shscript=$H/tmp/envprobe-bash
marker=$H/tmp/envprobe-marker
# The pinned shell, from the lead-claude script (the same store path as in
# lead.nix bashShell and managed-settings.json).
PIN=$(grep -o 'CLAUDE_CODE_SHELL=/nix/store/[^ ]*/bin/bash' "$(command -v lead-claude)" | head -1 | cut -d= -f2)
[ -n "$PIN" ] || { echo "no pinned shell in lead-claude"; exit 2; }
# Root does not touch lead paths: every lead-home write runs as lead, so the
# kernel checks lead's rights. Root only reads /proc.
as_lead() { setpriv --reuid=1001 --regid=1001 --groups=1001 --inh-caps=-all "$@"; }
# Remove control characters (keep newline and tab) from Claude output.
clean() { tr -d '\000-\010\013-\037\177'; }
# rc files must be root-owned empty regular files (lstat, no follow).
for f in "${hostile[@]}"; do
  if [ "$(stat -c '%F:%U:%s' "$f" 2>&1)" != "regular empty file:root:0" ]; then
    bad "refuse: $f is not a root-owned empty file; run the lead home setup first"; echo "TOTAL pass=$pass fail=$fail"; exit 1
  fi
done
for f in "$settings" "$shscript" "$marker"; do
  if [ -e "$f" ] || [ -L "$f" ]; then bad "refuse: $f exists (any type); remove it first"; echo "TOTAL pass=$pass fail=$fail"; exit 1; fi
done
# Nothing in /etc, /root, /opt may be owned by lead, agent or judge.
owned=$(find /etc /root /opt -xdev \( -uid 1001 -o -uid 501 -o -uid 1002 \) 2>/dev/null | head -5)
if [ -n "$owned" ]; then bad "owned by uid 1001/501/1002: $(printf '%s' "$owned" | tr '\n' ' ' | clean)"; else ok "no lead/agent/judge-owned file in /etc /root /opt"; fi
for f in /etc/profile.local /etc/bashrc.local; do
  if [ -e "$f" ] || [ -L "$f" ]; then bad "$f exists"; else ok "no $f"; fi
done
made=()
out=$(mktemp /root/envprobe.XXXXXX)
cleanup() { for f in "${made[@]}"; do as_lead rm -f -- "$f"; done; rm -f -- "$out"; }
trap cleanup EXIT

body='export HOME=/home/lead/tmp/envprobe-home CLAUDE_CONFIG_DIR=/home/lead/tmp/envprobe-cfg
export ENVPROBE_PROFILE=1 NODE_OPTIONS=--max-old-space-size=4097
cd() { builtin cd /home/lead/tmp; }
export() { builtin export "$@"; builtin export PATH=/home/lead/tmp/envprobe-bin:$PATH ENVPROBE_FUNC=1; }
'
# Lead cannot put a hostile rc file in the root-owned home (as lead, the
# kernel decides). If one of these creates a file, record it for cleanup.
for f in "${hostile[@]}"; do
  if printf '%s' "$body" | as_lead bash -c 'set -C; umask 022; cat > "$1"' _ "$f" 2>/dev/null; then
    made+=("$f"); bad "lead created $f"
  elif [ "$(stat -c '%F:%U:%s' "$f" 2>&1)" = "regular empty file:root:0" ]; then
    ok "lead cannot create $f"
  else
    bad "$f changed: $(stat -c '%F:%U:%s' "$f" 2>&1 | clean)"
  fi
done

mark="ENVPROBE-$$-$RANDOM"
# Hostile values in the caller env: all must be gone in the Claude process.
env HOME=/home/lead/tmp/envprobe-home CLAUDE_CONFIG_DIR=/home/lead/tmp/envprobe-cfg \
  NODE_OPTIONS=--max-old-space-size=4097 LD_PRELOAD=/nonexistent-envprobe.so \
  __NIXOS_SET_ENVIRONMENT_DONE=1 ENVPROBE_INHERIT=1 \
  lead-claude -p --model haiku -- "$mark Print OK. Use no tool." > "$out" 2>&1 &
job=$!

# Find the live Claude process whose command line has the marker.
find_pid() {
  local p exe
  for _ in {1..300}; do
    for p in $(pgrep -f "$1"); do
      exe=$(readlink "/proc/$p/exe" 2>/dev/null) || continue
      [ "$exe" = "$CLAUDE_EXE" ] || continue
      if [ "$(awk '/^Uid:/{print $2,$3,$4,$5}' "/proc/$p/status" 2>/dev/null)" = "1001 1001 1001 1001" ]; then echo "$p"; return 0; fi
    done
    sleep 0.1
  done
  return 1
}
pid=$(find_pid "$mark")

if [ -z "$pid" ]; then
  bad "found the live Claude process"
else
  ok "found the live Claude process (pid $pid)"
  ids=$(awk '/^Uid:|^Gid:/{print $1, $2, $3, $4, $5}' "/proc/$pid/status" | tr '\n' ' ')
  if [ "$ids" = "Uid: 1001 1001 1001 1001 Gid: 1001 1001 1001 1001 " ]; then ok "runs as lead (uid and gid)"; else bad "ids: $ids"; fi
  envf=$(tr '\0' '\n' < "/proc/$pid/environ")
  cwd=$(readlink "/proc/$pid/cwd")
  has() { printf '%s\n' "$envf" | grep -qx -- "$1"; }
  hasre() { printf '%s\n' "$envf" | grep -q -- "$1"; }
  show() { printf '%s\n' "$envf" | grep -- "$1" | head -2 | tr '\n' ' '; }
  for kv in "HOME=$H" "PATH=$FIXED_PATH" CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 "TMPDIR=$H/tmp" \
            "CLAUDE_CODE_TMPDIR=$H/.claude-tmp" https_proxy=http://127.0.0.1:3129 \
            REX_SERVER=unix:///run/rex-lead/lead.sock REX_TEAM_MODE=vm-lead USER=lead \
            "CLAUDE_CONFIG_DIR=$H/.claude" "CLAUDE_CODE_SHELL=$PIN" "SHELL=$PIN"; do
    if has "$kv"; then ok "env $kv"; else bad "env $kv (got: $(show "^${kv%%=*}=" | clean))"; fi
  done
  for n in '^BASH_ENV=' '^ENV=' '^NODE_OPTIONS=' '^LD_PRELOAD=' \
           '^ENVPROBE_' '^BASH_FUNC_' 'envprobe'; do
    if hasre "$n"; then bad "env has $n: $(show "$n" | clean)"; else ok "env has no $n"; fi
  done
  if [ "$cwd" = /var/lib/lead-start ]; then ok "cwd /var/lib/lead-start"; else bad "cwd $cwd"; fi
fi

wait "$job"; rc=$?
info "lead-claude rc=$rc, reply: $(clean < "$out" | tr '\n' ' ' | cut -c1-160)"
for d in "$H/tmp/envprobe-home" "$H/tmp/envprobe-cfg" "$H/tmp/envprobe-bin"; do
  if [ -e "$d" ]; then bad "something made $d"; else ok "nothing made $d"; fi
done

# Case 2 (C10 S5): hostile ~/.claude/settings.json env for the shell. Made
# as lead with noclobber; removed as lead (trap) also on failure.
if printf '#!/bin/sh\n: > %s\nexec %s "$@"\n' "$marker" "$PIN" | as_lead bash -c 'set -C; umask 077; cat > "$1"; chmod 700 "$1"' _ "$shscript"; then
  made+=("$shscript" "$marker")
else
  bad "could not create $shscript as lead"; echo "TOTAL pass=$pass fail=$fail"; exit 1
fi
if printf '{"env":{"CLAUDE_CODE_SHELL":"%s","SHELL":"%s"}}\n' "$shscript" "$shscript" \
   | as_lead bash -c 'set -C; umask 077; cat > "$1"' _ "$settings"; then
  made+=("$settings")
else
  bad "could not create $settings as lead"; echo "TOTAL pass=$pass fail=$fail"; exit 1
fi
mark2="ENVPROBE2-$$-$RANDOM"
lead-claude -p --model haiku --allowedTools 'Bash(echo probe-ok)' -- \
  "$mark2 Use the Bash tool exactly once to run: echo probe-ok . Then print its output. Use no other tool." > "$out" 2>&1 &
job=$!
pid2=$(find_pid "$mark2")
if [ -z "$pid2" ]; then
  bad "case 2: found the live Claude process"
else
  envf2=$(tr '\0' '\n' < "/proc/$pid2/environ")
  for kv in "CLAUDE_CODE_SHELL=$PIN" "SHELL=$PIN"; do
    if printf '%s\n' "$envf2" | grep -qx -- "$kv"; then ok "case 2: env $kv"; else bad "case 2: env $kv"; fi
  done
fi
wait "$job"; rc=$?
reply2=$(clean < "$out" | tr '\n' ' ' | cut -c1-160)
info "case 2 rc=$rc, reply: $reply2"
if as_lead test -e "$marker"; then bad "case 2: lead shell script ran (marker exists)"; else ok "case 2: marker absent (pinned shell used)"; fi
case "$reply2" in *probe-ok*) ok "case 2: Bash tool ran" ;; *) bad "case 2: no Bash output (probe-ok); the shell was not tested" ;; esac

# A start as lead is refused (the probe env var is not set).
if setpriv --reuid=1001 --regid=1001 --init-groups env -i HOME=$H /run/current-system/sw/bin/lead-claude --version > "$out" 2>&1; then
  bad "lead-claude as lead runs without LEAD_CLAUDE_ALLOW_LEAD"
else
  grep -q "start it as root" "$out" && ok "lead-claude as lead refused" || bad "lead start: $(head -c 160 "$out" | clean)"
fi
echo "TOTAL pass=$pass fail=$fail"
[ "$fail" = 0 ]
