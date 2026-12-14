#!/usr/bin/env bash
# Live environment probe for lead-claude (review C8 M1, m2, m4; plan 10.20).
# Run as ROOT in agent-sandbox, the same way the user starts the lead:
#   orb run -m agent-sandbox -u root bash /root/vm-lead-env-probe.sh
# (install a root-owned copy first; check the hash).
# It puts hostile lead files in place (~/.bash_profile, ~/.bashrc,
# ~/.profile, ~/.bash_login), starts lead-claude as root with a hostile
# environment, then reads the uid, env and cwd of the live Claude process
# from /proc (not from the model). It never runs a lead file as root: no
# BASH_ENV or ENV is passed to the root part. It removes only the files that
# it made. Uses one short haiku call of the lead quota.
set -u
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 2; }
pass=0 fail=0
ok()  { pass=$((pass+1)); printf 'PASS %s\n' "$1"; }
bad() { fail=$((fail+1)); printf 'FAIL %s\n' "$1"; }
info() { printf 'INFO %s\n' "$*"; }

H=/home/lead
FIXED_PATH=/run/wrappers/bin:/run/current-system/sw/bin:/opt/orbstack-guest/bin
hostile=("$H/.bash_profile" "$H/.bashrc" "$H/.profile" "$H/.bash_login")
for f in "${hostile[@]}"; do
  [ -e "$f" ] && { echo "already there, remove it first: $f"; exit 2; }
done
made=()
out=$(mktemp /root/envprobe.XXXXXX)
cleanup() { for f in "${made[@]}"; do rm -f -- "$f"; done; rm -f -- "$out"; }
trap cleanup EXIT

body='export HOME=/home/lead/tmp/envprobe-home CLAUDE_CONFIG_DIR=/home/lead/tmp/envprobe-cfg
export ENVPROBE_PROFILE=1 NODE_OPTIONS=--max-old-space-size=4097
cd() { builtin cd /home/lead/tmp; }
export() { builtin export "$@"; builtin export PATH=/home/lead/tmp/envprobe-bin:$PATH ENVPROBE_FUNC=1; }
'
for f in "${hostile[@]}"; do
  printf '%s' "$body" > "$f"
  chown lead:lead "$f"; chmod 0644 "$f"
  made+=("$f")
done

mark="ENVPROBE-$$-$RANDOM"
# Hostile values in the caller env: all must be gone in the Claude process.
env HOME=/home/lead/tmp/envprobe-home CLAUDE_CONFIG_DIR=/home/lead/tmp/envprobe-cfg \
  NODE_OPTIONS=--max-old-space-size=4097 LD_PRELOAD=/nonexistent-envprobe.so \
  __NIXOS_SET_ENVIRONMENT_DONE=1 ENVPROBE_INHERIT=1 \
  lead-claude -p --model haiku -- "$mark Print OK. Use no tool." > "$out" 2>&1 &
job=$!

pid=""
for _ in {1..300}; do
  for p in $(pgrep -f "$mark"); do
    exe=$(readlink "/proc/$p/exe" 2>/dev/null) || continue
    case "$exe" in */bash|*/env|*/coreutils|*/setpriv) ;; *) pid=$p ;; esac
  done
  [ -n "$pid" ] && break
  sleep 0.1
done

if [ -z "$pid" ]; then
  bad "found the live Claude process"
else
  ok "found the live Claude process (pid $pid, exe $(readlink "/proc/$pid/exe"))"
  ids=$(awk '/^Uid:|^Gid:/{print $1, $2, $3, $4, $5}' "/proc/$pid/status" | tr '\n' ' ')
  if [ "$ids" = "Uid: 1001 1001 1001 1001 Gid: 1001 1001 1001 1001 " ]; then ok "runs as lead (uid and gid)"; else bad "ids: $ids"; fi
  envf=$(tr '\0' '\n' < "/proc/$pid/environ")
  cwd=$(readlink "/proc/$pid/cwd")
  has() { printf '%s\n' "$envf" | grep -qx -- "$1"; }
  hasre() { printf '%s\n' "$envf" | grep -q -- "$1"; }
  show() { printf '%s\n' "$envf" | grep -- "$1" | head -2 | tr '\n' ' '; }
  for kv in "HOME=$H" "PATH=$FIXED_PATH" CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 "TMPDIR=$H/tmp" \
            "CLAUDE_CODE_TMPDIR=$H/.claude-tmp" https_proxy=http://127.0.0.1:3129 \
            REX_SERVER=unix:///run/rex-lead/lead.sock REX_TEAM_MODE=vm-lead USER=lead; do
    if has "$kv"; then ok "env $kv"; else bad "env $kv (got: $(show "^${kv%%=*}="))"; fi
  done
  for n in '^CLAUDE_CONFIG_DIR=' '^BASH_ENV=' '^ENV=' '^NODE_OPTIONS=' '^LD_PRELOAD=' \
           '^ENVPROBE_' '^BASH_FUNC_' 'envprobe'; do
    if hasre "$n"; then bad "env has $n: $(show "$n")"; else ok "env has no $n"; fi
  done
  if [ "$cwd" = /var/lib/lead-start ]; then ok "cwd /var/lib/lead-start"; else bad "cwd $cwd"; fi
fi

wait "$job"; rc=$?
info "lead-claude rc=$rc, reply: $(tr '\n' ' ' < "$out" | cut -c1-160)"
for d in "$H/tmp/envprobe-home" "$H/tmp/envprobe-cfg" "$H/tmp/envprobe-bin"; do
  if [ -e "$d" ]; then bad "something made $d"; else ok "nothing made $d"; fi
done

# A start as lead is refused (the probe env var is not set).
if setpriv --reuid=1001 --regid=1001 --init-groups env -i HOME=$H /run/current-system/sw/bin/lead-claude --version > "$out" 2>&1; then
  bad "lead-claude as lead runs without LEAD_CLAUDE_ALLOW_LEAD"
else
  grep -q "start it as root" "$out" && ok "lead-claude as lead refused" || bad "lead start: $(head -c 160 "$out")"
fi
echo "TOTAL pass=$pass fail=$fail"
[ "$fail" = 0 ]
