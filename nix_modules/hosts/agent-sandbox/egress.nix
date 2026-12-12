# Egress allowlist: uid 501 (agent) may only reach a local squid (SNI peek-and-splice), which
# only forwards to the hosts below. Everything else from uid 501 is dropped.
let
  allowedHosts = [
    "radius.pi.dev"
    "radius.earendil.com"
    "api.anthropic.com"
    "openrouter.ai"
    "registry.npmjs.org"
    "pypi.org"
    "files.pythonhosted.org"
    "github.com"
    "codeload.github.com"
    "objects.githubusercontent.com"
    "forge.smol.ai"
  ];
in
{ config, lib, pkgs, ... }:

let
  sslDir = "/var/lib/squid-ssl";
  hosts = lib.concatStringsSep " " allowedHosts;
  indexed = lib.imap0 (i: h: { inherit i h; }) allowedHosts;
  # Per host: splice only if SNI was really sent (--client-requested) AND equals
  # the CONNECT host.
  pairs = lib.concatMapStrings ({ i, h }: ''
    acl c_${toString i} dstdomain -n ${h}
    acl s_${toString i} ssl::server_name --client-requested ${h}
  '') indexed;
  splices = lib.concatMapStrings ({ i, ... }: ''
    ssl_bump splice c_${toString i} s_${toString i} sni_sent
  '') indexed;

  # squid's ssl::server_name falls back to the CONNECT host when the ClientHello
  # has no SNI, so test SNI presence separately (%ssl::>sni is "-" when absent).
  sniHelper = pkgs.writeShellScript "squid-has-sni" ''
    while read -r sni _rest; do
      # squid URL-encodes the value; decode before testing.
      sni=$(printf '%b' "''${sni//%/\\x}")
      sni=''${sni//[[:space:]]/}
      if [ -n "$sni" ] && [ "$sni" != "-" ]; then echo OK; else echo ERR; fi
    done
  '';

  squidConf = ''
    http_port 127.0.0.1:3128 ssl-bump generate-host-certificates=off tls-cert=${sslDir}/cert.pem tls-key=${sslDir}/key.pem

    acl agent_local src 127.0.0.1/32 ::1/128
    acl allowed_dst dstdomain -n ${hosts}
    acl ip_literal dstdom_regex -n ^[0-9.]+$ ^\[?[0-9a-fA-F:]*:[0-9a-fA-F:.]*\]?$
    acl SSL_ports port 443
    acl HTTP_ports port 80 443
    acl CONNECT method CONNECT
    acl step1 at_step SslBump1
    external_acl_type has_sni ttl=0 negative_ttl=0 children-max=8 queue-size=1024 children-startup=2 %ssl::>sni ${sniHelper}
    acl sni_sent external has_sni
    ${pairs}
    # Peek at the ClientHello, splice (no decryption) only on SNI == CONNECT host.
    ssl_bump peek step1
    ${splices}ssl_bump terminate all

    http_access deny manager
    http_access deny !agent_local
    http_access deny ip_literal
    http_access allow CONNECT SSL_ports allowed_dst
    http_access deny CONNECT
    http_access allow allowed_dst HTTP_ports
    http_access deny all

    cache deny all

    cache_log       stdio:/var/log/squid/cache.log
    access_log      stdio:/var/log/squid/access.log
    pid_filename    /run/squid.pid
    cache_effective_user squid squid
    coredump_dir    /var/cache/squid
  '';
in
{
  # nscd would let uid 501 resolve any name via its socket, bypassing nftables.
  services.nscd.enable = false;
  # Required by the NixOS assertion when nscd is off (plain glibc NSS only).
  system.nssModules = lib.mkForce [ ];
  # Plain files/dns only; no systemd NSS modules.
  system.nssDatabases = {
    hosts = lib.mkForce [ "files" "dns" ];
    passwd = lib.mkForce [ "files" ];
    group = lib.mkForce [ "files" ];
    shadow = lib.mkForce [ "files" ];
  };
  # debugfs mount fails in the isolated container.
  systemd.suppressedSystemUnits = [ "sys-kernel-debug.mount" ];

  services.squid = {
    enable = true;
    # Runtime cert is absent at build time; parsed via system.checks instead.
    validateConfig = false;
    configText = squidConf;
  };

  # Build-time parse of the same config with a throwaway cert (Linux builders only).
  system.checks = [
    (pkgs.runCommand "squid-conf-check" { nativeBuildInputs = [ pkgs.openssl ]; } ''
      mkdir d
      openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=t \
        -keyout d/key.pem -out d/cert.pem 2>/dev/null
      sed -e "s#${sslDir}#$PWD/d#g" \
          -e "/^cache_effective_user/d" \
          -e "s#^pid_filename.*#pid_filename $PWD/p#" \
          ${pkgs.writeText "squid.conf" squidConf} > c
      ${config.services.squid.package}/bin/squid -k parse -f c
      touch $out
    '')
  ];

  # Throwaway self-signed cert that SslBump requires on http_port. Never trusted.
  systemd.services.squid-ssl-cert = {
    description = "Generate throwaway squid SslBump certificate";
    wantedBy = [ "squid.service" ];
    before = [ "squid.service" ];
    path = [ pkgs.openssl pkgs.coreutils ];
    serviceConfig = { Type = "oneshot"; RemainAfterExit = true; };
    script = ''
      umask 077
      install -d -m 0700 -o squid -g squid ${sslDir}
      if [ ! -s ${sslDir}/cert.pem ] || [ ! -s ${sslDir}/key.pem ]; then
        openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
          -subj "/CN=squid-sslbump-throwaway" \
          -keyout ${sslDir}/key.pem -out ${sslDir}/cert.pem
      fi
      chown squid:squid ${sslDir}/key.pem ${sslDir}/cert.pem
      chmod 0600 ${sslDir}/key.pem ${sslDir}/cert.pem
    '';
  };
  systemd.services.squid.requires = [ "squid-ssl-cert.service" ];
  systemd.services.squid.after = [ "squid-ssl-cert.service" ];

  networking.nftables.enable = true;
  networking.nftables.tables.agent-egress = {
    family = "inet";
    content = ''
      set agent_proxy_conns {
        type uid
        flags dynamic
        size 16
      }

      chain output {
        type filter hook output priority 0; policy accept;
        meta skuid 501 oif "lo" tcp dport 3128 ct state new add @agent_proxy_conns { meta skuid ct count over 256 } counter drop
        meta skuid 501 oif "lo" accept
        meta skuid 501 ct state established,related accept
        meta skuid 501 drop
      }
    '';
  };
}
