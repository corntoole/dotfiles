# agent-sandbox: NixOS host for an OrbStack ISOLATED machine.
# The machine must be created isolated, from macOS:
#   orb create --isolated --isolate-network --mount "$HOME/agent-work/vm:/work" --user agent nixos:25.11 agent-sandbox
#   Mount ONLY ~/agent-work/vm: VM uid 501 equals the Mac user, so anything
#   mounted is writable by agents. Build from a copy pushed to /root/flake.
# lead.nix adds user `lead` (uid 1001) and the Rex login server (plan s10).
{ config, lib, pkgs, modulesPath, devenvRev, ... }:

let
  # nixos-25.11 has CUE 0.15.1; the gpas-spec schema needs 0.17. This is the
  # official static release, the same version as the gpas-spec CI.
  cueRelease = pkgs.stdenvNoCC.mkDerivation rec {
    pname = "cue";
    version = "0.17.1";
    src = pkgs.fetchurl {
      url = "https://github.com/cue-lang/cue/releases/download/v${version}/cue_v${version}_linux_arm64.tar.gz";
      hash = "sha256-DXKb4w1SyVLKOPydy2ksqgnYRj+gtk31eBMSd5GD+80=";
    };
    sourceRoot = ".";
    dontStrip = true;
    installPhase = "install -D -m755 cue $out/bin/cue";
  };
in
{
  imports = [
    "${modulesPath}/virtualisation/lxc-container.nix"
    ./orbstack.nix
    ./egress.nix
    ./agent-tools.nix
    ./model-broker.nix
    ./provider-switch.nix
    ./lead.nix
    ./lead-transfer.nix
  ];

  networking.hostName = "agent-sandbox";

  nix.settings.experimental-features = [ "nix-command" "flakes" ];

  environment.systemPackages = with pkgs; [
    git
    jujutsu
    ripgrep
    fd
    jq
    curl
    # jsonschema and cue: the gpas-spec validation suite. Short term; the plan
    # is to give repo-specific tools with devenv.sh.
    (python3.withPackages (ps: [ ps.jsonschema ]))
    cueRelease
    # devenv must run from the agent's own store (NIX_REMOTE above): an
    # installed devenv cannot execute what it builds there. `nix shell` maps
    # that store to /nix/store.
    (writeShellScriptBin "devenv" ''
      exec nix shell github:NixOS/nixpkgs/${devenvRev}#devenv -c devenv "$@"
    '')
    nodejs_22
    gnumake
    tree
  ];

  # User-level npm prefix (pi and claude get installed here later), agent only.
  environment.extraInit = ''
    if [ "$(id -u)" = 501 ]; then
      export NPM_CONFIG_PREFIX=/home/agent/.npm-global
      # Own Nix store: the daemon refuses agent (allowed-users below).
      export NIX_REMOTE=/home/agent/nix-store
      export PATH="/home/agent/.npm-global/bin:$PATH"
      export http_proxy=http://127.0.0.1:3128 https_proxy=http://127.0.0.1:3128
      export HTTP_PROXY=http://127.0.0.1:3128 HTTPS_PROXY=http://127.0.0.1:3128
      export NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1
      export NODE_USE_ENV_PROXY=1
      export NODE_NO_WARNINGS=1
      export DISABLE_AUTOUPDATER=1
      export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
      export DISABLE_TELEMETRY=1
    fi
  '';

  # lxc-instance-common sets an empty root password; lock it so agent cannot su.
  users.users.root.hashedPassword = lib.mkForce "!";
  # Access is via `orb`, not password login; satisfy the lockout assertion.
  users.allowNoPasswordLogin = true;

  # Keep agent away from the nix daemon.
  nix.settings.allowed-users = [ "root" ];

  programs.nix-ld.enable = true;

  users.users.agent = {
    uid = 501;
    # simulate isNormalUser, but with an arbitrary UID
    isSystemUser = true;
    group = "users";
    createHome = true;
    home = "/home/agent";
    homeMode = "700";
    useDefaultShell = true;
    extraGroups = [ ];
  };

  security.sudo.enable = false;
  users.mutableUsers = false;

  time.timeZone = "America/Chicago";

  networking = {
    dhcpcd.enable = false;
    useDHCP = false;
    useHostResolvConf = false;
  };

  systemd.network = {
    enable = true;
    networks."50-eth0" = {
      matchConfig.Name = "eth0";
      networkConfig = {
        DHCP = "ipv4";
        IPv6AcceptRA = true;
      };
      linkConfig.RequiredForOnline = "routable";
    };
  };

  system.stateVersion = "25.11";
}
