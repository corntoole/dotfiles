# Lead and judge in the VM (plan section 10, option C; C5 in 10.10).
#
# - User `lead` (uid 1001, group lead, home 0700). The user starts the lead
#   from a Mac Rex pane:  orb run -m agent-sandbox -u lead lead-claude
# - User `judge` (uid 1002, group judge, home 0700): review judges only. Own
#   Claude login, own egress port (3130), own Rex account.
# - Rex login server (root), /run/rex: maps the lead uid, and root (OrbStack
#   SSH, the user's view from the Mac), to the `agent` account. Lead socket
#   /run/rex-lead/lead.sock. Every worker pane runs as `agent`.
# - Second login server, /run/rex-judge: maps the lead uid and root to the
#   `judge` account. Lead socket /run/rex-judge-lead/judge.sock. A Unix-socket
#   client cannot choose its account, so one instance per account.
# - Review input /var/lib/rex-review (lead writes, judge reads); judge results
#   /var/lib/rex-judge (judge writes, lead reads). agent can read neither.
# - Audit: persistent journald (login-server connections, lead-signer and
#   lead-export events), squid access log (lp=3128 agent, 3129 lead, 3130 judge).
{ config, lib, pkgs, ... }:

let
  leadUid = 1001;
  judgeUid = 1002;
  rex = config.services.rex.package;
  leadSockDir = "/run/rex-lead";
  leadSock = "${leadSockDir}/lead.sock";
  judgeSockDir = "/run/rex-judge-lead";
  judgeSock = "${judgeSockDir}/judge.sock";
  reviewDir = "/var/lib/rex-review";
  resultDir = "/var/lib/rex-judge";

  judgeAccounts = pkgs.writeText "rex-judge-accounts.jsonc" (builtins.toJSON {
    version = 1;
    accounts.judge.principals = [ "peer:${toString leadUid}" "peer:0" ];
    defaults = {
      "peer:${toString leadUid}" = "judge";
      "peer:0" = "judge";
    };
  });

  # The login server creates its sockets root:root 0600. Hand SOCK to the
  # lead; the directory stays root-owned so lead cannot swap the socket.
  sockOwner = name: sock: pkgs.writeShellScript name ''
    for _ in $(${pkgs.coreutils}/bin/seq 50); do
      [ -S ${sock} ] && break
      ${pkgs.coreutils}/bin/sleep 0.1
    done
    ${pkgs.coreutils}/bin/chown ${toString leadUid}:root ${sock}
    ${pkgs.coreutils}/bin/chmod 0600 ${sock}
  '';

  # Drop PATH entries under HOME (~/.nix-profile/bin and the like): they
  # are user-writable and come before /run/current-system/sw/bin
  # (review C6 m2).
  stripHomePath = ''
    _p=; _ifs=$IFS; IFS=:
    for _d in $PATH; do
      case "$_d" in "$HOME"|"$HOME"/*) ;; *) _p="''${_p:+$_p:}$_d" ;; esac
    done
    IFS=$_ifs; PATH=$_p; export PATH; unset _p _d _ifs
  '';

  proxyEnv = port: ''
    export http_proxy=http://127.0.0.1:${toString port} https_proxy=http://127.0.0.1:${toString port}
    export HTTP_PROXY=http://127.0.0.1:${toString port} HTTPS_PROXY=http://127.0.0.1:${toString port}
    export NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1
    export NODE_USE_ENV_PROXY=1
    export NODE_NO_WARNINGS=1
    export DISABLE_AUTOUPDATER=1
    export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1
    export DISABLE_TELEMETRY=1
  '';

  # Root-owned Claude Code (sandbox-install-claude, review C5 M2).
  systemClaude = "/opt/claude-code/bin/claude";
  # Start folder for lead-claude: root-owned and read-only, outside the lead
  # home (lead could rename a folder in its own home). Claude loads
  # CLAUDE.md and .claude/ from the cwd and its parents, so none of these may
  # be lead-writable (review C6 M1).
  leadSession = "/var/lib/lead-start";

  # No subuid/subgid ranges: user namespaces with other uids would leave the
  # per-uid nft rules (review C5 M3). egress.nix also drops uids >= 1000
  # that have no role.
  noSubIds = {
    autoSubUidGidRange = false;
    subUidRanges = lib.mkForce [ ];
    subGidRanges = lib.mkForce [ ];
  };

  # Start the lead's Claude with the login environment, in an empty folder
  # (no repo files in cwd), from the root-owned install.
  lead-claude = pkgs.writeShellApplication {
    name = "lead-claude";
    text = ''
      if [ "$(id -u)" != ${toString leadUid} ]; then
        echo "lead-claude: run as lead (uid ${toString leadUid})" >&2
        exit 1
      fi
      # shellcheck disable=SC2016
      exec ${pkgs.bashInteractive}/bin/bash -lc 'cd ${leadSession} && exec ${systemClaude} --strict-mcp-config "$@"' lead-claude "$@"
    '';
  };
in
{
  users.groups.lead.gid = leadUid;
  users.users.lead = {
    uid = leadUid;
    isNormalUser = true;
    group = "lead";
    home = "/home/lead";
    homeMode = "700";
    createHome = true;
    # Locked: access only via `orb run -u lead`.
    hashedPassword = "!";
  } // noSubIds;

  users.groups.judge.gid = judgeUid;
  users.users.judge = {
    uid = judgeUid;
    isNormalUser = true;
    group = "judge";
    home = "/home/judge";
    homeMode = "700";
    createHome = true;
    # "*" (not "!"): the login server refuses a locked account.
    hashedPassword = "*";
  } // noSubIds;

  # The login server refuses a locked target account ("!"). "*" matches no
  # password, so nobody can log in as agent with a password either.
  users.users.agent = { hashedPassword = "*"; } // noSubIds;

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

  systemd.tmpfiles.rules = [
    "d ${leadSockDir} 0755 root root -"
    "d ${judgeSockDir} 0755 root root -"
    "d ${reviewDir} 2750 lead judge -"
    "d ${resultDir} 2750 judge lead -"
    # Private temp dirs (review C4 M6, C5 m3).
    "d /home/lead/.tmp 0700 lead lead -"
    "d /home/judge/.tmp 0700 judge judge -"
    # Empty, root-owned start folder for lead-claude (review C5 M2, C6 M1).
    "d ${leadSession} 0555 root root -"
    # /opt holds /opt/claude-code and orbstack-guest (sourced by /etc/profile).
    "d /opt 0755 root root -"
    # Reset modes at each boot (review C5 B1).
    "z /home/lead 0700 lead lead -"
    "z /home/judge 0700 judge judge -"
    "d /home/lead/.claude 0700 lead lead -"
    "z /home/lead/.claude 0700 lead lead -"
    "d /home/lead/.claude/skills 0700 lead lead -"
    # The skill link is put back at each boot (review C5 M2). The target is
    # root-owned; Edit on ~/.claude is denied below.
    "L+ /home/lead/.claude/skills/rex-team - - - - /etc/lead/skills/rex-team"
  ];
  systemd.services.rex-login-server.serviceConfig.ExecStartPost = [
    (sockOwner "rex-lead-sock-owner" leadSock)
  ];

  systemd.services.rex-judge-login-server = {
    description = "Rex login server for the judge account";
    wantedBy = [ "multi-user.target" ];
    after = [ "network.target" ];
    environment.REX_RUNTIME_DIR = "/run/rex-judge";
    serviceConfig = {
      Type = "notify-reload";
      NotifyAccess = "main";
      ExecStart = lib.concatStringsSep " " [
        "${rex}/bin/rex login-server"
        "--listen unix:///run/rex-judge/login-server.sock"
        "--accounts ${judgeAccounts}"
        "--runtime-root /run/rex-judge"
        "--log-format text"
        "--pam=false"
        "--extra-listen unix://${judgeSock}"
      ];
      ExecStartPost = [ (sockOwner "rex-judge-sock-owner" judgeSock) ];
      KillMode = "process";
      OOMPolicy = "continue";
      Restart = "on-failure";
      RestartSec = "5s";
      RuntimeDirectory = "rex-judge";
      RuntimeDirectoryMode = "0755";
      RuntimeDirectoryPreserve = "yes";
    };
  };

  services.journald.extraConfig = ''
    Storage=persistent
  '';

  environment.systemPackages = [ pkgs.openssh lead-claude ];

  # Per-uid environment: own proxy port, own npm prefix, own Rex sockets.
  environment.extraInit = ''
    if [ "$(id -u)" = ${toString leadUid} ]; then
      # No ~/.npm-global/bin in PATH: Claude Code comes from ${systemClaude}.
      export NPM_CONFIG_PREFIX=/home/lead/.npm-global
      ${stripHomePath}
      export REX_AUTOSTART=false
      ${proxyEnv 3129}
      export TMPDIR=/home/lead/.tmp CLAUDE_CODE_TMPDIR=/home/lead/.tmp
      export REX_SERVER=unix://${leadSock}
      export REX_JUDGE_SERVER=unix://${judgeSock}
      export REX_TEAM_REVIEW_DIR=${reviewDir} REX_TEAM_RESULT_DIR=${resultDir}
      # rex-team skill: the lead runs in the VM (panes as agent, no orb).
      export REX_TEAM_MODE=vm-lead
      unset REX_BLOCK REX_SESSION REX_BIN_DIR
    fi
    if [ "$(id -u)" = ${toString judgeUid} ]; then
      export NPM_CONFIG_PREFIX=/home/judge/.npm-global
      # No ~/.npm-global/bin in PATH (review C6 m2): judge-writable.
      ${stripHomePath}
      export REX_AUTOSTART=false
      export TMPDIR=/home/judge/.tmp CLAUDE_CODE_TMPDIR=/home/judge/.tmp
      ${proxyEnv 3130}
    fi
  '';

  # Rules for every Claude in this VM, read-only (managed memory). The file
  # is scoped by role (lead, judge, agent).
  environment.etc."claude-code/CLAUDE.md".source = ./lead-CLAUDE.md;

  # rex-team skill for the lead, root-owned, from a reviewed copy in this
  # repo (review C4 M3). Edits in ~/repos/skills do not change it. The link
  # in ~/.claude/skills comes from tmpfiles (above).
  environment.etc."lead/skills/rex-team".source = ./lead-skills/rex-team;

  # Managed Claude Code policy for every Claude in this VM. Root-owned. The VM
  # is the sandbox; this keeps prompts on, allows only managed hooks, and
  # makes the Edit tools refuse the files that steer the next session, and
  # allows no MCP servers. Limit: Bash can still write these files, and in
  # auto mode a Bash command may run without a prompt (review C5 M2).
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON {
    allowManagedHooksOnly = true;
    allowedMcpServers = [ ];
    permissions = {
      disableBypassPermissionsMode = "disable";
      deny = [
        "Edit(~/.claude/**)"
        "Edit(~/.ssh/**)"
        "Edit(~/.config/**)"
        "Edit(~/.bashrc)"
        "Edit(~/.bash_profile)"
        "Edit(~/.profile)"
        "Edit(~/.npm-global/**)"
        "Edit(~/.local/**)"
        "Edit(~/.optmem/memo)"
        "Edit(~/.claude.json)"
        "Edit(~/.mcp.json)"
        "Edit(**/.mcp.json)"
        "Edit(**/.claude/settings.json)"
        "Edit(**/.claude/settings.local.json)"
        "Edit(~/.gitconfig)"
        "Edit(~/.jjconfig.toml)"
        "Edit(**/.git/config)"
        "Edit(**/.git/hooks/**)"
        "Edit(**/.jj/repo/config.toml)"
        "Edit(~/.npmrc)"
        # Anchored to HOME: "**/" rules are relative to the cwd, which is now
        # outside HOME (review C6 M1).
        "Edit(~/CLAUDE.md)"
        "Edit(~/CLAUDE.local.md)"
        "Edit(~/.bash_login)"
        "Edit(~/.bash_logout)"
        "Edit(~/**/.claude/**)"
        "Edit(~/**/.mcp.json)"
        "Edit(~/**/CLAUDE.local.md)"
        "Edit(~/repos/**/.git/**)"
        "Edit(~/repos/**/.jj/**)"
        "Read(~/.claude/.credentials.json)"
        "Read(~/.ssh/**)"
      ];
    };
  };
}
