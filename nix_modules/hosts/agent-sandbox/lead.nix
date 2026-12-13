# Lead in the VM (plan section 10, option C).
#
# - User `lead` (uid 1001, home 0700). The user starts the lead from a Mac Rex
#   pane:  orb run -m agent-sandbox -u lead claude
# - Rex login server (root). It maps the lead uid, and root (OrbStack SSH, the
#   user's view from the Mac), to the `agent` account only. Every pane that the
#   lead opens runs as `agent` in this VM. The lead never reaches the Mac Rex
#   server.
# - Audit: persistent journald (login-server connections, lead-export events
#   via logger with the real _UID), squid access log (lp=3128 agent,
#   lp=3129 lead).
{ config, lib, pkgs, ... }:

let
  leadUid = 1001;
  leadSockDir = "/run/rex-lead";
  leadSock = "${leadSockDir}/lead.sock";
in
{
  users.users.lead = {
    uid = leadUid;
    isNormalUser = true;
    group = "users";
    home = "/home/lead";
    homeMode = "700";
    createHome = true;
    # Locked: access only via `orb run -u lead`.
    hashedPassword = "!";
  };

  # The login server refuses a locked target account ("!"). "*" matches no
  # password, so nobody can log in as agent with a password either.
  users.users.agent.hashedPassword = "*";

  services.rex = {
    loginServer = {
      enable = true;
      pam = false;
      accounts.agent.principals = [ "peer:${toString leadUid}" "peer:0" ];
      defaults = {
        "peer:${toString leadUid}" = "agent";
        "peer:0" = "agent";
      };
      extraListen = [ "unix://${leadSock}" ];
    };
  };

  # The login server creates its sockets root:root 0600. Hand the lead socket
  # to the lead user; the directory stays root-owned so lead cannot swap it.
  systemd.tmpfiles.rules = [ "d ${leadSockDir} 0755 root root -" ];
  systemd.services.rex-login-server.serviceConfig.ExecStartPost = [
    (pkgs.writeShellScript "rex-lead-sock-owner" ''
      for _ in $(${pkgs.coreutils}/bin/seq 50); do
        [ -S ${leadSock} ] && break
        ${pkgs.coreutils}/bin/sleep 0.1
      done
      ${pkgs.coreutils}/bin/chown ${toString leadUid}:root ${leadSock}
      ${pkgs.coreutils}/bin/chmod 0600 ${leadSock}
    '')
  ];

  services.journald.extraConfig = ''
    Storage=persistent
  '';

  environment.systemPackages = [ pkgs.openssh ];

  # Lead environment: own proxy port, own npm prefix, the lead Rex socket.
  environment.extraInit = ''
    if [ "$(id -u)" = ${toString leadUid} ]; then
      export NPM_CONFIG_PREFIX=/home/lead/.npm-global
      export PATH="/home/lead/.npm-global/bin:$PATH"
      export http_proxy=http://127.0.0.1:3129 https_proxy=http://127.0.0.1:3129
      export HTTP_PROXY=http://127.0.0.1:3129 HTTPS_PROXY=http://127.0.0.1:3129
      export NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1
      export NODE_USE_ENV_PROXY=1
      export NODE_NO_WARNINGS=1
      export DISABLE_AUTOUPDATER=1
      export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
      export DISABLE_TELEMETRY=1
      export REX_SERVER=unix://${leadSock}
      # rex-team skill: the lead runs in the VM (panes as agent, no orb).
      export REX_TEAM_MODE=vm-lead
      unset REX_BLOCK REX_SESSION REX_BIN_DIR
    fi
  '';

  # VM lead rules, read-only. Link once, as lead:
  #   mkdir -p ~/.claude && ln -sfn /etc/lead/CLAUDE.md ~/.claude/CLAUDE.md
  environment.etc."lead/CLAUDE.md".source = ./lead-CLAUDE.md;

  # Managed Claude Code policy for every Claude in this VM (lead and agent
  # judges). Root-owned; neither user can change it. The VM is the sandbox;
  # this only keeps prompts on. (Claude's own bubblewrap sandbox in this
  # container is untested; see plan 10.4.)
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON {
    permissions.disableBypassPermissionsMode = "disable";
  };
}
