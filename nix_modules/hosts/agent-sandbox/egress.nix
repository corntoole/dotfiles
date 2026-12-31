# Egress allowlists. Each uid may only reach its own local squid port (SNI
# peek-and-splice); squid forwards only to that port's hosts. All other egress
# from these uids is dropped. A uid that is not in `roles` has no rule here:
# give every new login user a role.
#   agent (uid 501)  -> 127.0.0.1:3128 -> agentHosts
#   lead  (uid 1001) -> 127.0.0.1:3129 -> leadHosts
#   judge (uid 1002) -> 127.0.0.1:3130 -> judgeHosts
#   model-broker (uid 450) -> 127.0.0.1:3131 -> brokerHosts
# Only agent may connect to the model broker (127.0.0.1:940).
let
  broker = import ./model-broker-ports.nix;
  personalHosts = { openrouter = "openrouter.ai"; radius = "radius.pi.dev"; };
  agentUid = 501;
  agentHosts = [
    # No Radius hosts: agent uses the model broker (model-broker.nix). With
    # them, a worker could use a login of its own and go around the broker.
    "api.anthropic.com"
    # No Claude login hosts: agent has no Claude login since C5 (judges run
    # as `judge`, review C4 M2).
    personalHosts.openrouter
    "registry.npmjs.org"
    "pypi.org"
    "files.pythonhosted.org"
    "github.com"
    "codeload.github.com"
    "objects.githubusercontent.com"
    # GitHub release downloads redirect here.
    "release-assets.githubusercontent.com"
    # Nix binary cache, for the agent's own store (nix --store). The daemon
    # stays root-only (configuration.nix).
    "cache.nixos.org"
    "forge.smol.ai"
  ];
  # Claude Code API and login only. No git hosts: code leaves as signed bundles.
  leadHosts = [
    "api.anthropic.com"
    "claude.ai"
    "platform.claude.com"
    "console.anthropic.com"
    # No npm (review C5 m4): Claude Code comes from /opt/claude-code
    # (sandbox-install-claude, root). npm publish would be an exfil channel.
  ];
  # Claude Code API and login only (review judges, C5).
  judgeHosts = [
    "api.anthropic.com"
    "claude.ai"
    "platform.claude.com"
    "console.anthropic.com"
    # No npm: to update judge tools, add "registry.npmjs.org" here for one
    # agent-install-tools run only (user approval), then remove it.
  ];
  # The model broker holds the Radius key (model-broker.nix).
  brokerHosts = [ personalHosts.radius ];
  roles = [
    { name = "agent"; uid = agentUid; port = 3128; hosts = agentHosts; }
    { name = "lead"; uid = 1001; port = 3129; hosts = leadHosts; }
    { name = "judge"; uid = 1002; port = 3130; hosts = judgeHosts; }
    # proxyOnly: no other loopback service, only replies and its squid port.
    { name = "broker"; uid = broker.uid; port = broker.squid; hosts = brokerHosts; proxyOnly = true; }
  ];
in
{ config, lib, pkgs, ... }:

let
  sslDir = "/var/lib/squid-ssl";
  modeFile = "/run/squid-providers/mode.conf";
  offRule = "http_access deny personal_providers";
  onRule = "# Personal providers on";
  allHosts = lib.unique (lib.concatMap (r: r.hosts) roles);
  ports = map (r: r.port) roles;
  forRoles = f: lib.concatMapStrings f roles;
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
    ${forRoles (r: ''
    http_port 127.0.0.1:${toString r.port} ssl-bump generate-host-certificates=off tls-cert=${sslDir}/cert.pem tls-key=${sslDir}/key.pem
    '')}
    acl agent_local src 127.0.0.1/32 ::1/128
    ${forRoles (r: ''
    acl ${r.name}_port localport ${toString r.port}
    acl ${r.name}_dst dstdomain -n ${lib.concatStringsSep " " r.hosts}
    '')}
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
    acl personal_providers dstdomain -n ${lib.concatStringsSep " " (builtins.attrValues personalHosts)}
    include ${modeFile}
    ${forRoles (r: ''
    http_access allow CONNECT SSL_ports ${r.name}_port ${r.name}_dst
    '')}
    http_access deny CONNECT
    ${forRoles (r: ''
    http_access allow HTTP_ports ${r.name}_port ${r.name}_dst
    '')}
    http_access deny all

    shutdown_lifetime 2 seconds
    cache deny all

    cache_log       stdio:/var/log/squid/cache.log
    # Audit: %lp is the squid port: 3128 agent, 3129 lead, 3130 judge, 3131 broker.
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
          -e "s#${modeFile}#$PWD/mode.conf#g" \
          -e "/^cache_effective_user/d" \
          -e "s#^pid_filename.*#pid_filename $PWD/p#" \
          ${pkgs.writeText "squid.conf" squidConf} > c
      for rule in ${lib.escapeShellArgs [ onRule offRule ]}; do
        printf '%s\n' "$rule" > mode.conf
        ${config.services.squid.package}/bin/squid -k parse -f c
        echo "Parsed: $rule"
      done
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
  systemd.services.squid = {
    requires = [ "squid-ssl-cert.service" ];
    after = [ "squid-ssl-cert.service" ];
    serviceConfig = {
      RuntimeDirectory = "squid-providers";
      RuntimeDirectoryMode = "0755";
    };
    # Run before the NixOS module initializes Squid with this config.
    preStart = lib.mkBefore ''
      if [ -e /var/lib/sandbox-providers/off ]; then
        printf '%s\n' ${lib.escapeShellArg offRule} > ${modeFile}
      else
        printf '%s\n' ${lib.escapeShellArg onRule} > ${modeFile}
      fi
      chmod 0644 ${modeFile}
    '';
  };

  networking.nftables.enable = true;
  networking.nftables.tables.agent-egress = {
    family = "inet";
    content = let
      # One uid: only its own squid port on lo (rate-limited), other lo
      # traffic except the other squid ports, replies; drop the rest.
      chainFor = r: let
        uid = toString r.uid;
        others = lib.concatMapStringsSep ", " toString (lib.remove r.port ports);
      in ''
        meta skuid ${uid} oif "lo" tcp dport { ${others} } counter drop
        meta skuid ${uid} oif "lo" tcp dport ${toString r.port} ct state new add @proxy_conns_${uid} { meta skuid ct count over 256 } counter drop
        ${if r.proxyOnly or false
          then ''meta skuid ${uid} oif "lo" tcp dport ${toString r.port} accept''
          else ''meta skuid ${uid} oif "lo" accept''}
        meta skuid ${uid} ct state established,related accept
        meta skuid ${uid} counter drop
      '';
    in ''
      ${forRoles (r: ''
      set proxy_conns_${toString r.uid} {
        type uid
        flags dynamic
        size 16
      }
      '')}
      set broker_conns {
        type uid
        flags dynamic
        size 16
      }
      chain output {
        type filter hook output priority 0; policy accept;
        # Before the roles: their chains accept other loopback traffic.
        oif "lo" tcp dport ${toString broker.listen} meta skuid != ${toString agentUid} counter drop
        oif "lo" tcp dport ${toString broker.listen} ct state new add @broker_conns { meta skuid ct count over 256 } counter drop
        ${forRoles chainFor}
        # Nix builders (fixed-output fetches) keep egress.
        meta skgid ${toString config.ids.gids.nixbld} accept
        # Every other uid >= 1000 has no egress: users without a role, and
        # uids from user namespaces (review C5 M3). System users < 1000 and
        # root keep the default.
        meta skuid >= 1000 counter drop
      }
    '';
  };
}
