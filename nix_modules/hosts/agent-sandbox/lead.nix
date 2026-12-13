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

  # Start the lead's Claude in its home, with the login environment.
  lead-claude = pkgs.writeShellApplication {
    name = "lead-claude";
    text = ''
      if [ "$(id -u)" != ${toString leadUid} ]; then
        echo "lead-claude: run as lead (uid ${toString leadUid})" >&2
        exit 1
      fi
      # shellcheck disable=SC2016
      exec ${pkgs.bashInteractive}/bin/bash -lc 'cd "$HOME" && exec claude "$@"' lead-claude "$@"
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
  };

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

  systemd.tmpfiles.rules = [
    "d ${leadSockDir} 0755 root root -"
    "d ${judgeSockDir} 0755 root root -"
    "d ${reviewDir} 2750 lead judge -"
    "d ${resultDir} 2750 judge lead -"
    # Private temp dir for the lead (review C4 M6).
    "d /home/lead/.tmp 0700 lead lead -"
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
      export NPM_CONFIG_PREFIX=/home/lead/.npm-global
      export PATH="/home/lead/.npm-global/bin:$PATH"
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
      export PATH="/home/judge/.npm-global/bin:$PATH"
      ${proxyEnv 3130}
    fi
  '';

  # Rules for every Claude in this VM, read-only (managed memory). The file
  # is scoped by role (lead, judge, agent).
  environment.etc."claude-code/CLAUDE.md".source = ./lead-CLAUDE.md;

  # rex-team skill for the lead, root-owned, from a reviewed copy in this
  # repo (review C4 M3). Edits in ~/repos/skills do not change it. Link once,
  # as lead:  ln -sfn /etc/lead/skills/rex-team ~/.claude/skills/rex-team
  environment.etc."lead/skills/rex-team".source = ./lead-skills/rex-team;

  # Managed Claude Code policy for every Claude in this VM. Root-owned. The VM
  # is the sandbox; this keeps prompts on, allows only managed hooks, and
  # makes the Edit tools refuse the files that steer the next session. (Bash
  # can still write them; each Bash command needs the user's approval.)
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON {
    allowManagedHooksOnly = true;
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
        "Read(~/.claude/.credentials.json)"
        "Read(~/.ssh/**)"
      ];
    };
  };
}
