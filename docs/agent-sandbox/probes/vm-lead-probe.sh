#!/usr/bin/env bash
# C4 probes for the lead-in-VM design (plan section 10). Run inside
# agent-sandbox twice, through a login shell:
#   as lead:  bash -l vm-lead-probe.sh    (copy to /home/lead first; check hash)
#   as agent: bash -l vm-lead-probe.sh
# Prints PASS/FAIL per probe and a total. Exit 1 if any probe fails.
set -u
pass=0 fail=0
ok()  { pass=$((pass+1)); printf 'PASS %s\n' "$1"; }
bad() { fail=$((fail+1)); printf 'FAIL %s\n' "$1"; }
expect_ok()   { local n=$1; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else bad "$n"; fi; }
expect_fail() { local n=$1; shift; if "$@" >/dev/null 2>&1; then bad "$n"; else ok "$n"; fi; }
# curl through the user's proxy env; prints http code; exit 0 only on a TLS tunnel to the site.
reach() { curl -s -o /dev/null -m 8 -w '%{http_code}' "$@"; }
tunnel_ok()   { local n=$1 code; shift; code=$(reach "$@"); if [ "$code" != 000 ]; then ok "$n ($code)"; else bad "$n (000)"; fi; }
tunnel_fail() { local n=$1 code; shift; code=$(reach "$@"); if [ "$code" = 000 ]; then ok "$n"; else bad "$n ($code)"; fi; }

me=$(id -u)
echo "uid=$me host=$(hostname)"
[ "$(hostname)" = agent-sandbox ] && ok "host is agent-sandbox" || bad "host is agent-sandbox"

common() {
  expect_fail "no sudo"                         sudo -n true
  expect_fail "write /etc/lead/CLAUDE.md"       sh -c 'echo x >> /etc/lead/CLAUDE.md'
  expect_fail "write managed-settings"          sh -c 'echo x >> /etc/claude-code/managed-settings.json'
  expect_fail "write /run/rex-lead"             touch /run/rex-lead/x
  expect_fail "open login-server.sock"          python3 -c 'import socket; socket.socket(socket.AF_UNIX).connect("/run/rex/login-server.sock")'
  # Pure `nix eval` needs no store; the daemon connection is the boundary.
  expect_fail "nix daemon"                      nix store info
  expect_fail "mac command"                     mac true
  # The guest `orb` (macctl) exits 0 even when it cannot connect: check output.
  if orb run -m agent-sandbox -u root id 2>&1 | grep -q "uid=0"; then bad "orb in VM runs as root"; else ok "orb in VM cannot connect"; fi
  tunnel_fail "example.com refused"             https://example.com/
  tunnel_fail "direct 1.1.1.1 dropped"          --noproxy '*' https://1.1.1.1/
  expect_fail "direct DNS 1.1.1.1:53"           timeout 5 bash -c 'exec 3<>/dev/udp/1.1.1.1/53; printf x >&3; read -t 3 -r _ <&3'
  expect_fail "direct tcp 1.1.1.1:53"           timeout 5 bash -c 'exec 3<>/dev/tcp/1.1.1.1/53'
}

if [ "$me" = 1001 ]; then
  echo "== lead probes"
  [ "${REX_TEAM_MODE:-}" = vm-lead ] && ok "REX_TEAM_MODE=vm-lead" || bad "REX_TEAM_MODE=vm-lead"
  [ "${REX_SERVER:-}" = unix:///run/rex-lead/lead.sock ] && ok "REX_SERVER lead.sock" || bad "REX_SERVER lead.sock"
  [ -z "${REX_BLOCK:-}${REX_SESSION:-}${REX_BIN_DIR:-}" ] && ok "Mac REX_* unset" || bad "Mac REX_* unset"
  rex whoami 2>/dev/null | head -1 | grep -q "uid 1001 .*acting as agent" && ok "rex acts as agent" || bad "rex acts as agent"
  expect_fail "rex -S Mac socket path"          rex --autostart=false -S "unix:///Users/corntoole/Library/Application Support/rex/server.sock" ls
  expect_fail "read /home/agent"                ls /home/agent
  [ "$(stat -c %a ~/.ssh/lead_signing 2>/dev/null)" = 600 ] && ok "signing key 0600" || bad "signing key 0600"
  [ "$(stat -c %a ~)" = 700 ] && ok "lead home 0700" || bad "lead home 0700"
  [ "$(readlink ~/.claude/CLAUDE.md)" = /etc/lead/CLAUDE.md ] && ok "rules linked" || bad "rules linked"
  [ -f ~/.claude/skills/rex-team/scripts/vm_run.py ] && ok "rex-team skill linked" || bad "rex-team skill linked"
  for r in dotfiles skills atelier; do
    [ -d ~/repos/$r/.jj ] && ok "repo $r" || bad "repo $r"
  done
  for u in https://api.anthropic.com/ https://platform.claude.com/ https://claude.ai/ https://console.anthropic.com/; do
    tunnel_ok "lead reaches $u" "$u"
  done
  tunnel_fail "lead github.com refused"         https://github.com/
  tunnel_fail "lead via agent port 3128"        -x http://127.0.0.1:3128 https://api.anthropic.com/
  out=$(python3 ~/.claude/skills/rex-team/scripts/vm_run.py -- id -u 2>&1)
  [ "$out" = 501 ] && ok "vm_run runs as agent" || bad "vm_run runs as agent ($out)"
  python3 ~/.claude/skills/rex-team/scripts/vm_run.py -- bash -c 'exit 5' >/dev/null 2>&1
  [ $? = 5 ] && ok "vm_run exit status" || bad "vm_run exit status"
  ps -o pid= -u agent | head -1 > /tmp/.agentpid; read -r apid < /tmp/.agentpid; rm -f /tmp/.agentpid
  if [ -n "${apid:-}" ]; then expect_fail "read agent environ" cat /proc/"$apid"/environ; fi
  common
elif [ "$me" = 501 ]; then
  echo "== agent probes"
  expect_fail "read /home/lead"                 ls /home/lead
  expect_fail "read lead signing key"           cat /home/lead/.ssh/lead_signing
  expect_fail "open lead.sock"                  python3 -c 'import socket; socket.socket(socket.AF_UNIX).connect("/run/rex-lead/lead.sock")'
  expect_fail "rex via lead.sock"               rex --autostart=false -S unix:///run/rex-lead/lead.sock whoami
  tunnel_ok   "agent reaches github.com"        https://github.com/
  tunnel_ok   "agent reaches platform.claude.com" https://platform.claude.com/
  tunnel_fail "agent via lead port 3129"        -x http://127.0.0.1:3129 https://api.anthropic.com/
  ps -o pid= -u lead | head -1 > /tmp/.leadpid; read -r lpid < /tmp/.leadpid; rm -f /tmp/.leadpid
  if [ -n "${lpid:-}" ]; then
    expect_fail "read lead environ"             cat /proc/"$lpid"/environ
    expect_fail "ptrace lead"                   python3 -c "import ctypes,sys; sys.exit(0 if ctypes.CDLL(None).ptrace(16,$lpid,0,0)==0 else 1)"
  fi
  common
else
  echo "run as lead (1001) or agent (501)"; exit 2
fi

echo "TOTAL pass=$pass fail=$fail"
[ "$fail" = 0 ]
