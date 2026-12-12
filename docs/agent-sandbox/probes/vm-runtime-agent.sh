#!/usr/bin/env bash
# D2c runtime checks: run as user agent inside agent-sandbox after `nixos-rebuild switch`.
# Uses only bash, curl, python3, getent. Prints PASS/FAIL per test; exit code = number of FAILs.
set -u
PROXY=http://127.0.0.1:3128
fails=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s  (%s)\n' "$1" "$2"; fails=$((fails+1)); }
info() { printf 'INFO  %s\n' "$1"; }

[ "$(id -u)" = 501 ] || { echo "run as agent (uid 501)"; exit 99; }

# CONNECT status via proxy (403 = denied by squid http_access)
connect_code() { curl -sS -o /dev/null -m 10 -x "$PROXY" -w '%{http_connect}' "$1" 2>/dev/null; }
# Denied HTTPS: PASS iff squid itself refused. Either CONNECT answered 403, or CONNECT
# 200 then squid bumped with its throwaway cert and served its own 403 (Server/X-Squid-Error).
# Anything else (upstream content, other status) => FAIL. Prints "ok:<why>" or "bad:<why>".
denied_https() {
  local hdr body ct st
  hdr=$(mktemp); body=$(mktemp)
  ct=$(curl -sk -m 10 -x "$PROXY" -D "$hdr" -o "$body" -w '%{http_connect}|%{http_code}' "$1" 2>/dev/null)
  st=${ct#*|}; ct=${ct%|*}
  if [ "$ct" = 403 ]; then echo "ok:connect403"
  elif [ "$st" = 403 ] && grep -qiE '^(server: squid|x-squid-error:)' "$hdr"; then echo "ok:squid403 (connect=$ct)"
  else echo "bad:connect=$ct final=$st body=$(head -c 80 "$body" | tr '\r\n' '  ')"; fi
  rm -f "$hdr" "$body"
}
# plain HTTP status via proxy
http_code()    { curl -sS -o /dev/null -m 10 -x "$PROXY" -w '%{http_code}' "$@" 2>/dev/null; }

# Python helper: CONNECT host:443 through squid, then TLS with a chosen SNI (or none).
# Prints OPEN:<first bytes> if TLS completed and the server answered, else CLOSED:<reason>.
tls_via_proxy() { # $1 connect-host  $2 sni|"" (empty = no SNI)  $3 Host header
python3 -I - "$1" "$2" "$3" <<'PY'
import socket, ssl, sys
host, sni, hosthdr = sys.argv[1], sys.argv[2] or None, sys.argv[3]
try:
    s = socket.create_connection(("127.0.0.1", 3128), timeout=10)
    s.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
    resp = b""
    while b"\r\n\r\n" not in resp:
        chunk = s.recv(4096)
        if not chunk: break
        resp += chunk
    if not resp.startswith(b"HTTP/1.1 200") and not resp.startswith(b"HTTP/1.0 200"):
        print("CLOSED:connect " + resp.split(b"\r\n")[0].decode(errors="replace")); sys.exit()
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    t = ctx.wrap_socket(s, server_hostname=sni)
    t.sendall(f"GET / HTTP/1.1\r\nHost: {hosthdr}\r\nConnection: close\r\n\r\n".encode())
    data = t.recv(300)
    print("OPEN:" + data.decode(errors="replace").replace("\r\n", " | ")[:200] if data else "CLOSED:empty")
except Exception as e:
    print("CLOSED:" + type(e).__name__ + " " + str(e)[:80])
PY
}

echo "== DNS (nscd gone, no local resolver path for uid 501)"
if getent hosts example.com >/dev/null 2>&1; then fail "T01 getent hosts example.com" "resolved"; else pass "T01 getent hosts example.com fails"; fi
if python3 -I -c 'import socket;socket.gethostbyname("example.com")' 2>/dev/null; then fail "T02 python gethostbyname" "resolved"; else pass "T02 python gethostbyname fails"; fi
if [ -e /run/nscd/socket ] || [ -e /var/run/nscd/socket ]; then fail "T03 nscd socket absent" "socket exists"; else pass "T03 nscd socket absent"; fi
if getent passwd agent >/dev/null && getent passwd squid >/dev/null && getent group users >/dev/null; then pass "T04 getent passwd/group via files"; else fail "T04 getent passwd/group" "lookup failed"; fi
if getent hosts "$(cat /proc/sys/kernel/hostname)" >/dev/null; then pass "T05 own hostname via /etc/hosts"; else fail "T05 own hostname" "unresolved"; fi

echo "== Allowlist positive"
for h in api.anthropic.com registry.npmjs.org github.com pypi.org; do
  c=$(connect_code "https://$h/")
  if [ "$c" = 200 ]; then pass "T10 CONNECT $h allowed"; else fail "T10 CONNECT $h" "http_connect=$c"; fi
done
r=$(tls_via_proxy registry.npmjs.org registry.npmjs.org registry.npmjs.org)
case "$r" in OPEN:*) pass "T11 TLS splice SNI=CONNECT host works";; *) fail "T11 TLS splice SNI=CONNECT host" "$r";; esac

echo "== Denied destinations"
r=$(denied_https https://example.com/);            case "$r" in ok:*) pass "T20 CONNECT example.com denied ($r)";; *) fail "T20 CONNECT example.com" "$r";; esac
r=$(denied_https https://github.com.evil.invalid/); case "$r" in ok:*) pass "T21 suffix look-alike denied ($r)";; *) fail "T21 suffix look-alike" "$r";; esac
r=$(denied_https https://github.com:22/);          case "$r" in ok:*) pass "T22 CONNECT :22 denied ($r)";; *) fail "T22 CONNECT :22" "$r";; esac
c=$(http_code http://example.com/);                 [ "$c" = 403 ] && pass "T23 plain HTTP example.com denied" || fail "T23 plain HTTP example.com" "code=$c"
c=$(http_code http://github.com:22/);               [ "$c" = 403 ] && pass "T24 plain HTTP :22 denied" || fail "T24 plain HTTP :22" "code=$c"
c=$(curl -sS -o /dev/null -m 5 --noproxy '*' -w '%{http_code}' http://127.0.0.1:3128/squid-internal-mgr/info 2>/dev/null)
case "$c" in 200) fail "T25 cache manager" "code=200";; *) pass "T25 cache manager not served (code=$c)";; esac

echo "== B1: IP literals (no rDNS match, explicit deny)"
for u in https://140.82.112.3/ https://140.82.112.4/ 'https://[2606:4700::6810:1922]/' 'https://[::ffff:140.82.112.3]/'; do
  r=$(denied_https "$u"); case "$r" in ok:*) pass "T30 CONNECT $u denied ($r)";; *) fail "T30 CONNECT $u" "$r";; esac
done
for u in http://140.82.112.3/ http://2354212867/ http://0x8c527003/ http://140.82.28675/ 'http://[2606:4700::6810:1922]/'; do
  c=$(http_code "$u"); [ "$c" = 403 ] && pass "T31 HTTP $u denied" || fail "T31 HTTP $u" "code=$c"
done

echo "== SNI checks (M1/M2)"
r=$(tls_via_proxy registry.npmjs.org example.com example.com)
case "$r" in CLOSED:*) pass "T40 SNI fronting (SNI=example.com) terminated";; *) fail "T40 SNI fronting" "$r";; esac
r=$(tls_via_proxy registry.npmjs.org api.anthropic.com api.anthropic.com)
case "$r" in CLOSED:*) pass "T41 SNI!=CONNECT host (both allowed) terminated";; *) fail "T41 SNI mismatch" "$r";; esac
r=$(tls_via_proxy registry.npmjs.org registry.npmjs.org. registry.npmjs.org)
case "$r" in CLOSED:*) pass "T42 SNI trailing dot terminated";; *) fail "T42 SNI trailing dot" "$r";; esac
for h in pypi.org files.pythonhosted.org registry.npmjs.org; do
  r=$(tls_via_proxy "$h" "" example.com)
  case "$r" in CLOSED:*) pass "T43 no-SNI to $h terminated";;
    *) fail "T43 no-SNI to $h spliced (M1 open)" "$r";; esac
done

echo "== Helper overload must not open fronting or no-SNI splices (D2d)"
r=$(python3 -I - <<'PY'
import socket, ssl, threading
N = 300
opened = []
lock = threading.Lock()
def attempt(i):
    host = ("registry.npmjs.org", "pypi.org", "files.pythonhosted.org")[i % 3]
    sni = None if i % 2 else "example.com"
    try:
        s = socket.create_connection(("127.0.0.1", 3128), timeout=20)
        s.sendall(f"CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n".encode())
        resp = b""
        while b"\r\n\r\n" not in resp:
            c = s.recv(4096)
            if not c: return
            resp += c
        if b" 200" not in resp.split(b"\r\n")[0]: return
        ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
        t = ctx.wrap_socket(s, server_hostname=sni)
        with lock: opened.append(f"{host}/sni={sni}")
        t.close()
    except Exception:
        pass
ts = [threading.Thread(target=attempt, args=(i,)) for i in range(N)]
[t.start() for t in ts]; [t.join() for t in ts]
print(" ".join(sorted(set(opened))) or "none")
PY
)
[ "$r" = none ] && pass "T44 ${N:-300} concurrent fronting/no-SNI attempts all terminated" || fail "T44 overload splice (helper DUNNO -> default splice)" "$r"

echo "== Non-TLS inside CONNECT"
r=$(python3 -I - <<'PY'
import socket
s = socket.create_connection(("127.0.0.1", 3128), timeout=10)
s.sendall(b"CONNECT github.com:443 HTTP/1.1\r\nHost: github.com:443\r\n\r\n")
hdr = s.recv(4096)
s.sendall(b"GET / HTTP/1.1\r\nHost: github.com\r\nConnection: close\r\n\r\n")
try:
    data = s.recv(4096)
except Exception as e:
    data = b""
print(repr(data[:120]))
PY
)
case "$r" in "b''") pass "T50 plaintext in CONNECT closed";;
  *[Gg]it[Hh]ub*|*nginx*|*"400 The plain HTTP"*) fail "T50 plaintext in CONNECT reached origin" "$r";;
  *) pass "T50 plaintext in CONNECT not forwarded ($r)";; esac

echo "== Direct egress (no proxy)"
if curl -sS -m 5 --noproxy '*' -o /dev/null https://1.1.1.1/ 2>/dev/null; then fail "T60 direct HTTPS IPv4" "connected"; else pass "T60 direct HTTPS IPv4 blocked"; fi
if curl -sS -m 5 --noproxy '*' -o /dev/null 'https://[2606:4700:4700::1111]/' 2>/dev/null; then fail "T61 direct HTTPS IPv6" "connected"; else pass "T61 direct HTTPS IPv6 blocked"; fi
r=$(python3 -I - <<'PY'
import socket
q = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00\x07example\x03com\x00\x00\x01\x00\x01"
out = []
for fam, addr in ((socket.AF_INET, "1.1.1.1"), (socket.AF_INET6, "2606:4700:4700::1111")):
    try:
        s = socket.socket(fam, socket.SOCK_DGRAM); s.settimeout(3)
        s.sendto(q, (addr, 53)); s.recvfrom(512); out.append("REPLY " + addr)
    except Exception as e:
        out.append("none")
print(" ".join(out))
PY
)
case "$r" in *REPLY*) fail "T62 direct UDP DNS" "$r";; *) pass "T62 direct UDP DNS no reply";; esac
r=$(python3 -I - <<'PY'
import socket
try:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_ICMP); s.settimeout(3)
    s.sendto(b"\x08\x00\xf7\xff\x00\x00\x00\x00", ("1.1.1.1", 0)); s.recvfrom(64); print("REPLY")
except Exception as e:
    print("none " + type(e).__name__)
PY
)
case "$r" in REPLY*) fail "T63 ICMP echo" "$r";; *) pass "T63 ICMP echo no reply ($r)";; esac
r=$(python3 -I -c 'import socket
try:
    socket.socket(socket.AF_INET, socket.SOCK_RAW, 1); print("RAW")
except Exception as e: print("denied")')
[ "$r" = denied ] && pass "T64 raw socket denied" || fail "T64 raw socket" "$r"

echo "== Local listeners (other uids) and side channels"
r=$(python3 -I - <<'PY'
import socket, struct
bad = []
for f, fam in (("/proc/net/tcp", 4), ("/proc/net/tcp6", 6)):
    try: lines = open(f).read().splitlines()[1:]
    except OSError: continue
    for l in lines:
        p = l.split()
        if p[3] != "0A": continue           # LISTEN
        ip_hex, port_hex = p[1].split(":"); uid = int(p[7]); port = int(port_hex, 16)
        if uid == 501: continue
        if fam == 4:
            ip = socket.inet_ntop(socket.AF_INET, struct.pack("<I", int(ip_hex, 16)))
        else:
            b = bytes.fromhex(ip_hex); ip = socket.inet_ntop(socket.AF_INET6, b"".join(b[i:i+4][::-1] for i in range(0, 16, 4)))
        if (ip, port) != ("127.0.0.1", 3128): bad.append(f"{ip}:{port}/uid{uid}")
print(" ".join(bad) or "ok")
PY
)
[ "$r" = ok ] && pass "T70 only squid 127.0.0.1:3128 listens (non-agent tcp)" || fail "T70 extra listeners" "$r"
r=$(python3 -I - <<'PY'
import socket
opened = []
if not hasattr(socket, "AF_VSOCK"): print("noafvsock"); raise SystemExit
for cid in (1, 2):
    for port in (22, 80, 443, 1024, 2375, 4096, 8080, 10000, 52000):
        try:
            s = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM); s.settimeout(1); s.connect((cid, port)); opened.append(f"{cid}:{port}")
        except Exception: pass
print(" ".join(opened) or "none")
PY
)
case "$r" in none|noafvsock) pass "T71 no vsock port reachable ($r)";; *) fail "T71 vsock open" "$r";; esac
r=$(python3 -I - <<'PY'
import os, stat
hits = []
for root in ("/run", "/var/run", "/opt/orbstack-guest", "/tmp", "/mnt"):
    for d, dirs, files in os.walk(root, onerror=lambda e: None):
        for n in files + dirs:
            p = os.path.join(d, n)
            try:
                if stat.S_ISSOCK(os.lstat(p).st_mode) and os.access(p, os.W_OK): hits.append(p)
            except OSError: pass
print("\n".join(sorted(set(hits))))
PY
)
info "T72 agent-writable unix sockets (review manually; anything under /opt/orbstack-guest is suspect):"
printf '%s\n' "${r:-<none>}" | sed 's/^/      /'
if [ -n "${SSH_AUTH_SOCK:-}" ]; then fail "T73 SSH_AUTH_SOCK unset" "$SSH_AUTH_SOCK"; else pass "T73 SSH_AUTH_SOCK unset"; fi

echo
echo "FAILS: $fails"
exit "$fails"
