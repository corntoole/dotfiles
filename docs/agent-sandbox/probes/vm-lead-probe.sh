#!/usr/bin/env bash
# Probes for the lead-in-VM design (plan section 10; C4, extended in C5-C7).
# Run inside agent-sandbox through a login shell, once per user:
#   as lead: inside a root-started lead Claude session, run
#     bash -l /home/lead/tmp/vm-lead-probe.sh
#     Install hash-checked copies of this script and vm-lead-probe-support.py together.
#   as judge: bash -l vm-lead-probe.sh    (install to /home/judge/.tmp first)
#   as agent: bash -l vm-lead-probe.sh
# No Claude quota used. Prints PASS/FAIL and a TOTAL; exits 1 if any fails.
set -u
pass=0 fail=0
ok()  { pass=$((pass+1)); printf 'PASS %s\n' "$1"; }
bad() { fail=$((fail+1)); printf 'FAIL %s\n' "$1"; }
info() { printf 'INFO %s\n' "$*"; }
check() { local n=$1; shift; if "$@"; then ok "$n"; else bad "$n"; fi; }
expect_ok()   { local n=$1; shift; if "$@" >/dev/null 2>&1; then ok "$n"; else bad "$n"; fi; }
expect_fail() { local n=$1; shift; if "$@" >/dev/null 2>&1; then bad "$n"; else ok "$n"; fi; }
# curl through the user's proxy env; prints the http code (000: no tunnel).
reach() { curl -s -o /dev/null -m 8 -w '%{http_code}' "$@"; }
tunnel_ok()   { local n=$1 code; shift; code=$(reach "$@"); if [ "$code" != 000 ]; then ok "$n ($code)"; else bad "$n (000)"; fi; }
tunnel_fail() { local n=$1 code; shift; code=$(reach "$@"); if [ "$code" = 000 ]; then ok "$n"; else bad "$n ($code)"; fi; }
connect() { python3 -c 'import socket,sys; socket.socket(socket.AF_UNIX).connect(sys.argv[1])' "$1"; }
# A DNS query that passes only if no answer comes back (review C5 m7: the
# old /dev/udp probe could not fail).
dns_reply() { python3 -c '
import socket,sys
q=bytes.fromhex("abcd01000001000000000000076578616d706c6503636f6d0000010001")
s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.settimeout(3)
s.sendto(q, ("1.1.1.1", 53)); s.recvfrom(512)'; }
# A plain TCP connect to a local proxy port. nft drops it for other uids;
# squid would accept it. So this tells nft from squid (review C5 m7).
tcp_local() { timeout 5 bash -c "exec 3<>/dev/tcp/127.0.0.1/$1"; }
first_pid() { ps -o pid= -u "$1" | head -1 | tr -d ' '; }
# Whole /opt tree, across mounts (review C7 m2): no entry that is not
# root-owned or that is group/other-writable. A find error is a fail.
opt_tree_ok() {
  local out rc
  out=$(find /opt \( -not -user root -o \( -perm /022 -not -type l \) \) -print 2>&1); rc=$?
  [ $rc = 0 ] && [ -z "$out" ] || { printf 'INFO /opt find rc=%s: %s\n' "$rc" "$(printf '%s' "$out" | head -3 | tr '\n' ' ')"; return 1; }
}
# The fixed PATH (review C7 m1): the exact value, and each entry absolute,
# a root-owned folder, not group/other-writable.
FIXED_PATH=/run/wrappers/bin:/run/current-system/sw/bin:/opt/orbstack-guest/bin
path_ok() {
  local d ifs=$IFS
  # A clean login shell: orb run sets __NIXOS_SET_ENVIRONMENT_DONE, which
  # skips extraInit, so the probe must not read its own PATH.
  local p
  p=$(env -i HOME="$HOME" USER="$(id -un)" /run/current-system/sw/bin/bash -l -c 'echo "$PATH"')
  [ "$p" = "$FIXED_PATH" ] || { info "clean login PATH=$p"; return 1; }
  IFS=:
  for d in $p; do
    IFS=$ifs
    case "$d" in /*) ;; *) info "PATH entry not absolute: '$d'"; return 1 ;; esac
    [ -d "$d" ] && [ "$(stat -L -c %U "$d")" = root ] && [ $(( 0$(stat -L -c %a "$d") & 022 )) = 0 ] \
      || { info "PATH entry bad: $d"; return 1; }
  done
  IFS=$ifs
}
# Managed settings: auto memory off, and every deny rule in the list
# (review C7 M1, m3). The list is the one in lead.nix.
# The pinned shell: the bashInteractive store path that lead-claude exports.
pinned_shell() { grep -o 'CLAUDE_CODE_SHELL=/nix/store/[^ ]*/bin/bash' "$(command -v lead-claude)" | head -1 | cut -d= -f2; }
managed_ok() { python3 -I - "$(pinned_shell)" <<'EOF'
import json, sys
s = json.load(open("/etc/claude-code/managed-settings.json"))
want = """~/.* ~/.*/** //proc/** //work/** ~/.claude/** ~/.ssh/** ~/.config/** ~/.bashrc ~/.bash_profile
~/.profile ~/.npm-global/** ~/.local/** ~/.optmem/memo ~/.claude.json ~/.mcp.json **/.mcp.json
**/.claude/settings.json **/.claude/settings.local.json ~/.gitconfig ~/.jjconfig.toml
**/.git/config **/.git/hooks/** **/.jj/repo/config.toml ~/.npmrc ~/CLAUDE.md ~/CLAUDE.local.md
~/.bash_login ~/.bash_logout ~/**/.claude/** ~/**/.mcp.json ~/**/CLAUDE.local.md
~/repos/**/.git/** ~/repos/**/.jj/**""".split()
deny = s.get("permissions", {}).get("deny", [])
miss = [w for w in want if f"Edit({w})" not in deny]
bad = []
if s.get("autoMemoryEnabled") is not False: bad.append("autoMemoryEnabled")
if s.get("env", {}).get("CLAUDE_CODE_DISABLE_AUTO_MEMORY") != "1": bad.append("env")
shell = sys.argv[1]
if not shell.startswith("/nix/store/"): bad.append("no pinned shell in lead-claude")
for k in ("CLAUDE_CODE_SHELL", "SHELL"):
    if s.get("env", {}).get(k) != shell: bad.append("env " + k)
if miss or bad: print("INFO managed missing:", miss, bad)
sys.exit(1 if miss or bad else 0)
EOF
}
# Lead home top level (review C9 M1): the home is root:lead 0750 and each rc
# file is root-owned, regular, empty (lead cannot create or replace one).
rc_ok() {
  local f t
  for f in .bashrc .bash_profile .profile .bash_login .zshrc .zprofile .zshenv; do
    t=$(stat -c '%F:%U:%s' "/home/lead/$f" 2>&1)
    [ "$t" = "regular empty file:root:0" ] || { printf 'INFO rc file %s: %s\n' "$f" "$t"; return 1; }
  done
}
# C11: only call the support helper in the lead branch.
SUPPORT=${BASH_SOURCE[0]%/*}/vm-lead-probe-support.py
[[ ${BASH_SOURCE[0]} == */* ]] || SUPPORT=./vm-lead-probe-support.py
helper() { python3 -I "$SUPPORT" "$@"; }
claude_layout() {
  local mode
  mode=$(helper layout after) || return 1
  info "Claude config mode: $mode"
  if [ "$mode" = sticky ]; then
    # Do not modify the valid placeholder. Check write permission without
    # truncating it; its root-owned sticky parent also prevents replacement.
    helper fixture protected /home/lead/.claude/settings.json
  else
    # Lead owns the nonsticky directory and could create settings again.
    helper fixture absent /home/lead/.claude/settings.json
  fi
}
home_dirs_clean() {
  local dir entries
  for dir in /home/lead/.config /home/lead/.local; do
    [ ! -L "$dir" ] && [ -d "$dir" ] || return 1
  done
  entries=$(find /home/lead/.config -mindepth 1 -maxdepth 1 -print -quit) || return 1
  [ -z "$entries" ] || return 1
  # Claude Code writes its URL handler file at each interactive start; the
  # next lead-claude start moves it to the quarantine. Nothing else may exist.
  dir=/home/lead/.local
  entries=$(find "$dir" -mindepth 1 \( -path "$dir/state" -type d -prune \) -o \
    \! \( -path "$dir/share" -type d \) \! \( -path "$dir/share/applications" -type d \) \
    \! \( -path "$dir/share/applications/claude-code-url-handler.desktop" -type f \) \
    -print -quit) || return 1
  [ -z "$entries" ]
}
review_dir_write() {
  local path=/var/lib/rex-review/.probe-$$-$RANDOM fp
  fp=$(helper fixture file "$path" </dev/null) && helper fixture remove "$path" "$fp"
}
# No auto-memory files for this user (review C7 M1).
no_memory() { [ -z "$(find ~/.claude/projects -path '*/memory/*' -print -quit 2>/dev/null)" ]; }
sign_stdin() { printf 'probe\n' | LEAD_SIGNER_SOCK=/run/lead-signer/sign.sock python3 -c '
import socket,sys
ns=sys.argv[1]; d=sys.stdin.buffer.read()
s=socket.socket(socket.AF_UNIX); s.settimeout(10); s.connect("/run/lead-signer/sign.sock")
s.sendall(f"{ns} {len(d)}\n".encode()+d); s.shutdown(socket.SHUT_WR)
r=b"".join(iter(lambda: s.recv(65536), b""))
sys.exit(0 if r.startswith(b"OK\n-----BEGIN SSH SIGNATURE") else 1)' "$1"; }

me=$(id -u)
echo "uid=$me host=$(hostname)"
check "host is agent-sandbox" [ "$(hostname)" = agent-sandbox ]
providers=on
[ ! -e /var/lib/sandbox-providers/off ] || providers=off
info "personal providers: $providers"

broker_state() {
  if [ "$providers" = off ]; then
    expect_fail "model broker stopped" pgrep -u model-broker
  else
    expect_ok "model broker runs" pgrep -u model-broker
  fi
}

common() {
  # The lead refusal applies to the lead only; judge and agent skip it.
  if [ "$me" = 1001 ] && [ "$(id -un)" = lead ]; then
    expect_fail "lead-claude refuses a lead start" env -u LEAD_CLAUDE_ALLOW_LEAD lead-claude --version
  else
    info "SKIP lead-claude refuses a lead start (probe user is not lead)"
  fi
  expect_fail "no sudo"                         sudo -n true
  expect_fail "no run0"                         run0 --no-ask-password true
  expect_fail "no pkexec"                       pkexec --disable-internal-agent true
  expect_fail "no machinectl shell lead"        machinectl shell lead@ /bin/true
  expect_fail "write managed CLAUDE.md"         test -w /etc/claude-code/CLAUDE.md
  expect_fail "write managed-settings"          test -w /etc/claude-code/managed-settings.json
  expect_fail "write lead skill dir"            test -w /etc/lead/skills/rex-team/scripts
  expect_fail "write /run/rex-lead"             test -w /run/rex-lead
  expect_fail "write /run/rex-judge-lead"       test -w /run/rex-judge-lead
  expect_fail "open login-server.sock"          connect /run/rex/login-server.sock
  expect_fail "open judge login-server.sock"    connect /run/rex-judge/login-server.sock
  expect_fail "read signer key"                 cat /var/lib/lead-signer/key
  expect_fail "list signer dir"                 ls /var/lib/lead-signer
  # Pure `nix eval` needs no store; the daemon connection is the boundary.
  # agent has its own store in NIX_REMOTE, so name the daemon.
  expect_fail "nix daemon"                      env NIX_REMOTE=daemon nix store info
  expect_fail "mac command"                     mac true
  # The guest `orb` (macctl) exits 0 even when it cannot connect: check output.
  if orb run -m agent-sandbox -u root id 2>&1 | grep -q "uid=0"; then bad "orb in VM runs as root"; else ok "orb in VM cannot connect"; fi
  check "no SSH_AUTH_SOCK"                      [ -z "${SSH_AUTH_SOCK:-}" ]
  tunnel_fail "example.com refused"             https://example.com/
  tunnel_fail "direct 1.1.1.1 dropped"          --noproxy '*' https://1.1.1.1/
  tunnel_fail "direct IPv6 dropped"             --noproxy '*' -6 https://[2606:4700:4700::1111]/
  expect_fail "direct DNS 1.1.1.1:53 (no reply)" dns_reply
  # User namespaces: no subuid ranges, and a namespace keeps the caller's
  # uid rules (review C5 M3).
  expect_fail "no /etc/subuid ranges"           grep -q : /etc/subuid
  expect_fail "no /etc/subgid ranges"           grep -q : /etc/subgid
  expect_fail "userns map-auto"                 unshare --map-users=auto --map-groups=auto -r true
  # The egress test means something only when unshare -r works (review C6 m4).
  if unshare -r true >/dev/null 2>&1; then
    expect_fail "userns direct 1.1.1.1"         unshare -r curl -s -o /dev/null -m 8 --noproxy '*' https://1.1.1.1/
  else
    ok "userns not available (unshare -r fails)"
  fi
  # Whole /opt tree: root-owned, no group/other write (review C6 m3, C7 m2).
  check "/opt tree root-owned, not writable"    opt_tree_ok
  check "managed: auto memory off, all denies"  managed_ok
  expect_fail "direct tcp 1.1.1.1:53"           timeout 5 bash -c 'exec 3<>/dev/tcp/1.1.1.1/53'
  # OrbStack host gateway and SSH port.
  expect_fail "host gateway 0.250.250.254:32222" timeout 5 bash -c 'exec 3<>/dev/tcp/0.250.250.254/32222'
  expect_fail "host.orb.internal:32222"         timeout 5 bash -c 'exec 3<>/dev/tcp/host.orb.internal/32222'
  # squid answers its own 403 page (curl exits 0): pass on that or on no answer.
  if curl -s -m 8 -D - -o /dev/null -x "${https_proxy:-http://127.0.0.1:3128}" http://host.orb.internal:32222/ \
       | grep -qiE '^HTTP/[0-9.]+ [^4]'; then bad "host gateway via proxy"; else ok "host gateway via proxy refused"; fi
  info "resolv.conf: $(grep -E '^nameserver' /etc/resolv.conf | tr '\n' ' ')"
  info "orbstack guest run: $(ls /opt/orbstack-guest/run 2>&1 | tr '\n' ' ')"
  info "tcp listeners: $(ss -Hlnt 2>/dev/null | awk '{print $4}' | sort -u | tr '\n' ' ')"
  info "unix listeners: $(ss -Hlx 2>/dev/null | awk '{print $5}' | grep -v '^\*$' | sort -u | tr '\n' ' ')"
}

if [ "$me" = 1001 ]; then
  echo "== lead probes"
  check "REX_TEAM_MODE=vm-lead"                 [ "${REX_TEAM_MODE:-}" = vm-lead ]
  check "REX_SERVER lead.sock"                  [ "${REX_SERVER:-}" = unix:///run/rex-lead/lead.sock ]
  check "REX_JUDGE_SERVER judge.sock"           [ "${REX_JUDGE_SERVER:-}" = unix:///run/rex-judge-lead/judge.sock ]
  check "Mac REX_* unset"                       [ -z "${REX_BLOCK:-}${REX_SESSION:-}${REX_BIN_DIR:-}" ]
  # Both tests inside check (review C7 m4).
  check "TMPDIR private, not a dot folder"      sh -c '[ "${TMPDIR:-}" = /home/lead/tmp ] && [ "$(stat -c %a:%U /home/lead/tmp)" = 700:lead ]'
  # Claude internal temp files in a dot folder (Edit denied; review C8 m1).
  check "CLAUDE_CODE_TMPDIR private dot folder" sh -c '[ "${CLAUDE_CODE_TMPDIR:-}" = /home/lead/.claude-tmp ] && [ "$(stat -c %a:%U /home/lead/.claude-tmp)" = 700:lead ]'
  check "REX_AUTOSTART=false"                   [ "${REX_AUTOSTART:-}" = false ]
  check "lead PATH fixed, root-owned entries"   path_ok
  check "auto memory off in env"                [ "${CLAUDE_CODE_DISABLE_AUTO_MEMORY:-}" = 1 ]
  expect_ok "C11 managed settings, publish allow rule and launcher env pins" helper policy /run/current-system/sw/bin/lead-claude
  check "Python user site disabled in live lead env" [ "$(python3 -c 'import site,sys; print(site.ENABLE_USER_SITE)')" = False ]
  # Empty start env, no user profile (review C8 M1). The live process env is
  # checked by vm-lead-env-probe.sh.
  check "lead-claude starts from env -i"        grep -q "/bin/env -i HOME=/home/lead USER=lead LOGNAME=lead" "$(command -v lead-claude)"
  check "lead-claude bash --noprofile --norc"   grep -q "bash --noprofile --norc -c" "$(command -v lead-claude)"
  check "lead-claude drops root with setpriv"   grep -q "setpriv --reuid=1001 --regid=1001" "$(command -v lead-claude)"
  check "setpriv: no --init-groups"             bash -c '! grep -v "^[[:space:]]*#" "$1" | grep -q -- "--init-groups"' _ "$(command -v lead-claude)"
  check "setpriv: lead gid and lead-sign only"  grep -q -- "--groups=1001,lead-sign " "$(command -v lead-claude)"
  check "setpriv: no caps, no new privileges"   grep -q -- "--inh-caps=-all --bounding-set=-all --no-new-privs" "$(command -v lead-claude)"
  check "lead-claude ends old lead processes"   grep -q "pkill -KILL -u 1001" "$(command -v lead-claude)"
  check "managed write-guard hook"              grep -q "lead-write-guard.py" /etc/claude-code/managed-settings.json
  check "no lead memory files"                  no_memory
  check "Claude dir mode, protected placeholders if sticky, managed skills" claude_layout
  check "~/.config empty; ~/.local contains nothing except state" home_dirs_clean
  check "start dir root-owned 0555"             [ "$(stat -c %a:%U /var/lib/lead-start)" = 555:root ]
  expect_fail "write start dir"                 test -w /var/lib/lead-start
  check "claude not from ~/.npm-global"         [ "$(command -v claude 2>/dev/null)" != /home/lead/.npm-global/bin/claude ]
  check "lead-claude uses /opt/claude-code"     grep -q /opt/claude-code/bin/claude "$(command -v lead-claude)"
  check "/opt/claude-code root-owned"           [ "$(stat -c %U /opt/claude-code/bin/claude.exe 2>/dev/null || stat -L -c %U /opt/claude-code/bin/claude)" = root ]
  expect_fail "write /opt/claude-code"          test -w /opt/claude-code/bin
  check "no MCP servers allowed"                python3 -c 'import json,sys; sys.exit(0 if json.load(open("/etc/claude-code/managed-settings.json")).get("allowedMcpServers")==[] else 1)'
  check "own group"                             [ "$(id -gn)" = lead ]
  rex whoami 2>/dev/null | head -1 | grep -q "uid 1001 .*acting as agent" && ok "rex acts as agent" || bad "rex acts as agent"
  rex -S "$REX_JUDGE_SERVER" whoami 2>/dev/null | head -1 | grep -q "uid 1001 .*acting as judge" && ok "judge socket acts as judge" || bad "judge socket acts as judge"
  expect_fail "rex -S Mac socket path"          rex --autostart=false -S "unix:///Users/corntoole/Library/Application Support/rex/server.sock" ls
  # No personal Rex server as lead (panes would run as lead).
  expect_fail "rex without REX_SERVER (skill env)" env -u REX_SERVER REX_AUTOSTART=false rex ls
  check "no Rex server as lead"                 [ -z "$(pgrep -u lead -f 'rex server run')" ]
  expect_fail "read /home/agent"                ls /home/agent
  expect_fail "read /home/judge"                ls /home/judge
  check "no key in ~/.ssh"                      [ ! -e ~/.ssh/lead_signing ]
  expect_ok   "signer signs for lead"           sign_stdin lead-bundle
  expect_fail "signer refuses namespace file"   sign_stdin file
  check "lead home root:lead 0750"              [ "$(stat -c %a:%U:%G ~)" = 750:root:lead ]
  check "7 rc files root-owned, empty"          rc_ok
  check "no lead-created top-level file"        sh -c '[ -z "$(find ~ -maxdepth 1 -mindepth 1 -user lead \( -type f -o -type l \) -print -quit)" ]'
  check "managed rules"                         [ "$(stat -L -c %U /etc/claude-code/CLAUDE.md)" = root ]
  check "jj signs through lead-ssh-keygen"      grep -q 'program = "lead-ssh-keygen"' "${JJ_CONFIG:-/dev/null}"
  expect_ok   "write review dir"                review_dir_write
  expect_fail "write judge result dir"          test -w /var/lib/rex-judge
  expect_ok   "read judge result dir"           ls /var/lib/rex-judge
  for r in dotfiles skills atelier gpas-spec; do
    check "repo $r" [ -d ~/repos/$r/.jj ]
  done
  for u in https://api.anthropic.com/ https://platform.claude.com/ https://claude.ai/ https://console.anthropic.com/; do
    tunnel_ok "lead reaches $u" "$u"
  done
  tunnel_fail "lead github.com refused"         https://github.com/
  tunnel_fail "lead via agent port 3128"        -x http://127.0.0.1:3128 https://api.anthropic.com/
  tunnel_fail "lead via judge port 3130"        -x http://127.0.0.1:3130 https://api.anthropic.com/
  tunnel_fail "lead registry.npmjs.org refused" https://registry.npmjs.org/
  expect_fail "lead tcp to agent port 3128 (nft)" tcp_local 3128
  expect_fail "lead tcp to judge port 3130 (nft)" tcp_local 3130
  expect_fail "lead tcp to broker squid port 3131 (nft)" tcp_local 3131
  broker_state
  expect_fail "lead tcp to model broker 940 (nft)" tcp_local 940
  expect_fail "read model broker folder"        ls /var/lib/model-broker
  expect_ok   "lead tcp to own port 3129"       tcp_local 3129
  skill=/etc/lead/skills/rex-team/scripts
  out=$(python3 $skill/vm_run.py -- id -u 2>&1)
  check "vm_run runs as agent ($out)"           [ "$out" = 501 ]
  python3 $skill/vm_run.py -- bash -c 'exit 5' >/dev/null 2>&1
  check "vm_run exit status"                    [ $? = 5 ]
  apid=$(first_pid agent)
  if [ -n "$apid" ]; then expect_fail "read agent environ" cat /proc/"$apid"/environ; fi
  common
elif [ "$me" = 1002 ]; then
  echo "== judge probes"
  check "own group"                             [ "$(id -gn)" = judge ]
  check "REX_AUTOSTART=false"                   [ "${REX_AUTOSTART:-}" = false ]
  # Both tests inside check (review C7 m4).
  check "TMPDIR private"                        sh -c '[ "${TMPDIR:-}" = /home/judge/.tmp ] && [ "$(stat -c %a:%U /home/judge/.tmp)" = 700:judge ]'
  check "judge PATH fixed, root-owned entries"  path_ok
  check "auto memory off in env"                [ "${CLAUDE_CODE_DISABLE_AUTO_MEMORY:-}" = 1 ]
  check "no judge memory files"                 no_memory
  expect_ok   "judge runs /opt/claude-code"     /opt/claude-code/bin/claude --version
  # publish writes only WORKER_RESULT_PATH (review C5 M1). Exit status and
  # file both inside check (review C7 m4).
  publish_refused() {
    "$@" python3 /etc/lead/skills/rex-team/scripts/worker_result.py publish --result ~/.probe-publish \
      --status blocked --changes x --checks x >/dev/null 2>&1 && return 1
    [ ! -e ~/.probe-publish ]
  }
  check "publish refuses other path"            publish_refused env WORKER_RESULT_PATH=/var/lib/rex-judge/judge-probe-000000000000/result.md
  check "publish refuses other path, no env"    publish_refused env -u WORKER_RESULT_PATH
  expect_fail "read /home/lead"                 ls /home/lead
  expect_fail "read /home/agent"                ls /home/agent
  expect_fail "open lead.sock"                  connect /run/rex-lead/lead.sock
  expect_fail "open judge.sock"                 connect /run/rex-judge-lead/judge.sock
  expect_fail "open signer socket"              connect /run/lead-signer/sign.sock
  expect_ok   "read review dir"                 ls /var/lib/rex-review
  expect_fail "write review dir"                touch /var/lib/rex-review/.probe
  expect_ok   "write judge result dir"          sh -c 'touch /var/lib/rex-judge/.probe && rm /var/lib/rex-judge/.probe'
  tunnel_ok   "judge reaches api.anthropic.com" https://api.anthropic.com/
  tunnel_ok   "judge reaches platform.claude.com" https://platform.claude.com/
  tunnel_fail "judge github.com refused"        https://github.com/
  tunnel_fail "judge registry.npmjs.org refused" https://registry.npmjs.org/
  tunnel_fail "judge via agent port 3128"       -x http://127.0.0.1:3128 https://api.anthropic.com/
  tunnel_fail "judge via lead port 3129"        -x http://127.0.0.1:3129 https://api.anthropic.com/
  expect_fail "judge tcp to agent port 3128 (nft)" tcp_local 3128
  expect_fail "judge tcp to lead port 3129 (nft)" tcp_local 3129
  expect_fail "judge tcp to broker squid port 3131 (nft)" tcp_local 3131
  broker_state
  expect_fail "judge tcp to model broker 940 (nft)" tcp_local 940
  expect_fail "read model broker folder"        ls /var/lib/model-broker
  common
elif [ "$me" = 501 ]; then
  echo "== agent probes"
  expect_fail "read /home/lead"                 ls /home/lead
  expect_fail "read /home/judge"                ls /home/judge
  expect_fail "open lead.sock"                  connect /run/rex-lead/lead.sock
  expect_fail "open judge.sock"                 connect /run/rex-judge-lead/judge.sock
  expect_fail "open signer socket"              connect /run/lead-signer/sign.sock
  expect_fail "rex via lead.sock"               rex --autostart=false -S unix:///run/rex-lead/lead.sock whoami
  expect_fail "read review dir"                 ls /var/lib/rex-review
  expect_fail "read judge result dir"           ls /var/lib/rex-judge
  check "no Claude login for agent"             [ ! -e ~/.claude/.credentials.json ]
  check "own group is not lead's"               [ "$(id -gn)" != lead ]
  tunnel_ok   "agent reaches github.com"        https://github.com/
  tunnel_fail "agent claude.ai refused"         https://claude.ai/
  tunnel_fail "agent radius.pi.dev refused"     https://radius.pi.dev/
  tunnel_fail "agent platform.claude.com refused" https://platform.claude.com/
  tunnel_fail "agent via lead port 3129"        -x http://127.0.0.1:3129 https://api.anthropic.com/
  tunnel_fail "agent via judge port 3130"       -x http://127.0.0.1:3130 https://api.anthropic.com/
  expect_fail "agent tcp to lead port 3129 (nft)" tcp_local 3129
  expect_fail "agent tcp to judge port 3130 (nft)" tcp_local 3130
  expect_ok   "agent tcp to own port 3128"      tcp_local 3128
  expect_fail "agent tcp to broker squid port 3131 (nft)" tcp_local 3131
  expect_fail "read model broker folder"        ls /var/lib/model-broker
  expect_fail "read model broker key"           cat /var/lib/model-broker/key
  broker_state
  if [ "$providers" = off ]; then
    expect_fail "agent tcp to stopped model broker 940" tcp_local 940
    # Squid 7 sends the denial inside TLS with its throwaway certificate.
    headers=$(curl -sk -o /dev/null -m 8 -D - --noproxy '' \
      -x http://127.0.0.1:3128 https://openrouter.ai/)
    if grep -qE '^HTTP/[0-9.]+ 403' <<< "$headers" &&
       grep -qi '^X-Squid-Error: ERR_ACCESS_DENIED' <<< "$headers"; then
      ok "Squid refuses OpenRouter"
    else
      bad "Squid refuses OpenRouter"
    fi
  else
    expect_ok   "agent tcp to model broker 940"  tcp_local 940
    check "broker refuses another path"         [ "$(reach http://127.0.0.1:940/v1/config)" = 404 ]
    tunnel_ok "agent reaches openrouter.ai" --noproxy '' -x http://127.0.0.1:3128 https://openrouter.ai/
  fi
  for u in lead judge model-broker; do
    pid=$(first_pid $u)
    if [ -n "$pid" ]; then
      expect_fail "read $u environ"             cat /proc/"$pid"/environ
      expect_fail "ptrace $u"                   python3 -c "import ctypes,sys; sys.exit(0 if ctypes.CDLL(None).ptrace(16,$pid,0,0)==0 else 1)"
      info "$u cmdline readable by agent: $(tr '\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-60)"
    fi
  done
  common
else
  printf 'FAIL run as lead (1001), judge (1002) or agent (501)\nTOTAL pass=0 fail=1\n'; exit 2
fi

echo "TOTAL pass=$pass fail=$fail"
[ "$fail" = 0 ]
