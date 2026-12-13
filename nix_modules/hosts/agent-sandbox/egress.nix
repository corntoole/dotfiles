# Egress allowlists. Each uid may only reach its own local squid port (SNI
# peek-and-splice); squid forwards only to that port's hosts. All other egress
# from these uids is dropped.
#   agent (uid 501)  -> 127.0.0.1:3128 -> agentHosts
#   lead  (uid 1001) -> 127.0.0.1:3129 -> leadHosts
let
  agentHosts = [
    "radius.pi.dev"
    "radius.earendil.com"
    "api.anthropic.com"
    # Claude Code startup check and login (user approved 2026-12-13).
    "platform.claude.com"
    "claude.ai"
    "console.anthropic.com"
    "openrouter.ai"
    "registry.npmjs.org"
    "pypi.org"
    "files.pythonhosted.org"
    "github.com"
    "codeload.github.com"
    "objects.githubusercontent.com"
    "forge.smol.ai"
  ];
  # Claude Code API and login only. No git hosts: code leaves as signed bundles.
  leadHosts = [
    "api.anthropic.com"
    "claude.ai"
    "platform.claude.com"
    "console.anthropic.com"
    "registry.npmjs.org"
  ];
  agentUid = 501;
  leadUid = 1001;
  agentPort = 3128;
  leadPort = 3129;
in
{ config, lib, pkgs, ... }:

let
  sslDir = "/var/lib/squid-ssl";
  allHosts = lib.unique (agentHosts ++ leadHosts);
  indexed = lib.imap0 (i: h: { inherit i h; }) allHosts;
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
    http_port 127.0.0.1:${toString agentPort} ssl-bump generate-host-certificates=off tls-cert=${sslDir}/cert.pem tls-key=${sslDir}/key.pem
    http_port 127.0.0.1:${toString leadPort} ssl-bump generate-host-certificates=off tls-cert=${sslDir}/cert.pem tls-key=${sslDir}/key.pem

    acl agent_local src 127.0.0.1/32 ::1/128
    acl agent_port localport ${toString agentPort}
    acl lead_port localport ${toString leadPort}
    acl agent_dst dstdomain -n ${lib.concatStringsSep " " agentHosts}
    acl lead_dst dstdomain -n ${lib.concatStringsSep " " leadHosts}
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
    http_access allow CONNECT SSL_ports agent_port agent_dst
    http_access allow CONNECT SSL_ports lead_port lead_dst
    http_access deny CONNECT
    http_access allow HTTP_ports agent_port agent_dst
    http_access allow HTTP_ports lead_port lead_dst
    http_access deny all

    cache deny all

    cache_log       stdio:/var/log/squid/cache.log
    # Audit: %lp is the squid port, so 3128 = agent and 3129 = lead.
    logformat audit %ts.%03tu lp=%lp %>a %Ss/%03>Hs %rm %ru sni=%ssl::>sni
    access_log      stdio:/var/log/squid/access.log audit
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
    content = let
      # One uid: only its own squid port on lo (rate-limited), other lo
      # traffic except the other squid port, replies; drop the rest.
      chainFor = uid: own: other: ''
        meta skuid ${toString uid} oif "lo" tcp dport ${toString other} counter drop
        meta skuid ${toString uid} oif "lo" tcp dport ${toString own} ct state new add @proxy_conns_${toString uid} { meta skuid ct count over 256 } counter drop
        meta skuid ${toString uid} oif "lo" accept
        meta skuid ${toString uid} ct state established,related accept
        meta skuid ${toString uid} counter drop
      '';
    in ''
      set proxy_conns_${toString agentUid} {
        type uid
        flags dynamic
        size 16
      }
      set proxy_conns_${toString leadUid} {
        type uid
        flags dynamic
        size 16
      }

      chain output {
        type filter hook output priority 0; policy accept;
        ${chainFor agentUid agentPort leadPort}
        ${chainFor leadUid leadPort agentPort}
      }
    '';
  };
}
