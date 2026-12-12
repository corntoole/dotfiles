# Egress allowlist: uid 501 (agent) may only reach a local tinyproxy, which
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
  escape = lib.replaceStrings [ "." ] [ "\\." ];
  # Anchored, exact-match extended regex (tinyproxy matches the hostname).
  filterFile = pkgs.writeText "tinyproxy-filter"
    ("^(" + lib.concatMapStringsSep "|" escape allowedHosts + ")$\n");
in
{
  services.tinyproxy = {
    enable = true;
    settings = {
      Listen = "127.0.0.1";
      Port = 3128;
      Allow = [ "127.0.0.1" "::1" ];
      Filter = "${filterFile}";
      FilterType = "ere";
      FilterDefaultDeny = true;
      FilterURLs = false;
      FilterExtended = true;
      ConnectPort = 443;
    };
  };

  networking.nftables.enable = true;
  networking.nftables.tables.agent-egress = {
    family = "inet";
    content = ''
      chain output {
        type filter hook output priority 0; policy accept;
        meta skuid 501 oif "lo" accept
        meta skuid 501 ct state established,related accept
        meta skuid 501 drop
      }
    '';
  };
}
