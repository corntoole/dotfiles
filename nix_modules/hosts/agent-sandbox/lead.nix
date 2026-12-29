# Lead and judge in the VM (plan section 10, option C; C5 in 10.10).
#
# - User `lead` (uid 1001, group lead). Home /home/lead is root:lead 0750
#   (review C9 M1): lead cannot create or rename a top-level entry, so it
#   cannot plant an rc file or a shell choice that the next session runs.
#   createHome = false (update-users-groups.pl would chown/chmod the home at
#   each activation); activation script leadHome (lead-home-setup.py) and
#   tmpfiles own it. The top level holds lead-owned folders and empty
#   root-owned rc files only; anything else is moved to
#   /var/lib/lead-quarantine. The user starts the lead
#   from a Mac Rex pane:  orb run -m agent-sandbox -u root lead-claude
#   (as root: `orb run -u lead` runs the lead-writable ~/.bash_profile first;
#   review C8 M1).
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

  # Fixed PATH of root-owned folders for lead and judge (review C7 m1; was a
  # filter that removed HOME entries, review C6 m2). No empty, relative or
  # user-writable entry. The OrbStack profile-late adds its entries only
  # when PATH has no /opt/orbstack-guest/bin, so this PATH stays as it is.
  # rex_claude.py JUDGE_PATH has the same value.
  # NixOS set-environment runs `export PATH="/run/wrappers/bin:$PATH"` after
  # extraInit, so extraInit sets only the tail (fixedPathTail); a login shell
  # then has exactly fixedPath. lead-claude and the judge pane set the full
  # value after the login shell.
  fixedPathTail = "/run/current-system/sw/bin:/opt/orbstack-guest/bin";
  fixedPath = "/run/wrappers/bin:${fixedPathTail}";

  # Env for every lead and judge Claude: the fixed PATH and no auto memory
  # (review C7 M1: all lead sessions share one memory folder, and Claude
  # loads its MEMORY.md at each start with no prompt).
  # CLAUDE_CONFIG_DIR keeps Claude's global config in ~/.claude/.claude.json
  # (nothing written at the top of the root-owned HOME). The shell is pinned
  # to a store path (CLAUDE_CODE_SHELL, SHELL): a lead-owned settings.json
  # env cannot override managed settings or the process env that way.
  # One let value per pinned value: claudeEnv and the managed env below use
  # the same text.
  bashShell = "${pkgs.bashInteractive}/bin/bash";
  noUserSite = "1";
  # Root-owned jj and git config (review C10 M1): jj reads JJ_CONFIG instead
  # of ~/.config/jj (a lead-writable file could set the signing program,
  # fix.tools, a pager or a diff tool), git reads an empty global file. The
  # content is today's ~/.config/jj/config.toml of the lead
  # (lead-signing-setup in lead-transfer.nix). `lead-ssh-keygen` is a package
  # of lead-transfer.nix (not in scope here), so it is found by name on the
  # fixed PATH (/run/current-system/sw/bin). lead_export.py and lead_clone.py
  # need no user git config: jj commits take name and email from this jj
  # config, `git init`/`fetch`/`bundle create`/`rev-parse` need no identity.
  # lead_clone.py drops every GIT_* variable (also GIT_CONFIG_GLOBAL), so its
  # git then reads ~/.gitconfig (cannot exist: root-owned home, quarantined
  # at activation) and ~/.config/git/config (quarantined at each start).
  leadJjConfig = pkgs.writeText "lead-jj-config.toml" ''
    [user]
    name = "lead"
    email = "lead@agent-sandbox"

    [signing]
    behavior = "own"
    backend = "ssh"
    key = "/var/lib/lead-signer/key.pub"

    [signing.backends.ssh]
    program = "lead-ssh-keygen"
    allowed-signers = "/var/lib/lead-signer/allowed_signers"
  '';
  leadGitConfig = pkgs.writeText "lead-gitconfig" "";
  # Repo .git/config stays lead-writable (git needs it); lead-home-setup.py
  # drops all but plain keys at each start. Command-scope pins (GIT_CONFIG_COUNT beats repo config) for the keys that
  # run a program on a plain git log/diff/status, plus pager variables (C11
  # judge MAJOR-2). Filter drivers and diff.external have no safe pin: the
  # config cleanup removes them.
  gitPins = {
    GIT_CONFIG_COUNT = "5";
    GIT_CONFIG_KEY_0 = "core.fsmonitor";
    GIT_CONFIG_VALUE_0 = "false";
    GIT_CONFIG_KEY_1 = "core.hooksPath";
    GIT_CONFIG_VALUE_1 = "/dev/null";
    GIT_CONFIG_KEY_2 = "core.pager";
    GIT_CONFIG_VALUE_2 = "cat";
    GIT_CONFIG_KEY_3 = "core.attributesFile";
    GIT_CONFIG_VALUE_3 = "/dev/null";
    GIT_CONFIG_KEY_4 = "safe.bareRepository";
    GIT_CONFIG_VALUE_4 = "explicit";
    GIT_PAGER = "cat";
    PAGER = "cat";
  };
  gitPinsExport = lib.concatStringsSep " "
    (lib.mapAttrsToList (k: v: "${k}=${v}") gitPins);

  # claudeEnv is for the lead's Claude only. HOME, TMPDIR and
  # CLAUDE_CODE_TMPDIR are here and NOT in the managed env: managed settings
  # apply to every Claude in the VM (lead and judge) and these differ per
  # role (judge: /home/judge, /home/judge/.tmp).
  claudeEnv = "export PATH=${fixedPath} CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 CLAUDE_CONFIG_DIR=/home/lead/.claude CLAUDE_CODE_SHELL=${bashShell} SHELL=${bashShell} PYTHONNOUSERSITE=${noUserSite} JJ_CONFIG=${leadJjConfig} GIT_CONFIG_GLOBAL=${leadGitConfig} ${gitPinsExport} HOME=/home/lead TMPDIR=${leadTmp} CLAUDE_CODE_TMPDIR=${leadClaudeTmp}";

  # Review C10 B1 (plan 10.26): ~/.claude is lead-writable, and one approved
  # Bash call could plant settings.json, CLAUDE.md, a skill and more that
  # every later session loads. lead-claude (as root) therefore cleans
  # ~/.claude at each start (lead-home-setup.py --claude-dir). With
  # claudeDirSticky the folder is also root:lead 01770 with root-owned
  # placeholders for the steering names, so lead cannot recreate them during
  # a session. Research F1 found no proof that Claude Code works with a
  # sticky root-owned config folder: the Mac lead tests it live and sets this
  # to false if Claude fails; the start-time quarantine alone is then the fix
  # (a planted file works only within the session that planted it).
  claudeDirSticky = true;
  # Managed allow rule of the judge's publish command (was the judge pane's
  # --allowedTools rule). Nix copies ./lead-skills/rex-team to the store; this
  # is the same path as environment.etc."lead/skills/rex-team" resolves to,
  # and rex_claude.py builds the text from DEFAULT_WORKER_RESULT.resolve()
  # and JUDGE_PYTHON (/run/current-system/sw/bin/python3).
  systemPython = "/run/current-system/sw/bin/python3";
  judgePublishRule = "Bash(${systemPython} -I ${./lead-skills/rex-team}/scripts/worker_result.py publish:*)";
  initEnv = "export PATH=${fixedPathTail} CLAUDE_CODE_DISABLE_AUTO_MEMORY=1";

  # Lead scratch folder: not a dot folder, so the Write tool can use it
  # (Edit(~/.*/**) is denied below).
  leadTmp = "/home/lead/tmp";
  # Claude Code internal temp files: a dot folder, so the Edit tools cannot
  # change them (review C8 m1).
  leadClaudeTmp = "/home/lead/.claude-tmp";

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

  # Managed PreToolUse hook (review C9 m1): denies Edit, Write, NotebookEdit,
  # MultiEdit when the realpath of the target is under a denied path. Store
  # file, root-owned, absolute paths only.
  writeGuard = "${pkgs.python3}/bin/python3 -I ${./lead-write-guard.py}";

  # Root-owned lead home (review C9 M1). Runs as root at each activation; dir
  # fds only, never follows a lead path.
  leadHomeSetup = lib.concatStringsSep " " [
    "${pkgs.python3}/bin/python3 -I ${./lead-home-setup.py}"
    "--home /home/lead --quarantine /var/lib/lead-quarantine"
    "--lead-uid ${toString leadUid} --lead-gid ${toString leadUid}"
    "--setpriv ${pkgs.util-linux}/bin/setpriv --env ${pkgs.coreutils}/bin/env"
  ];

  # Root cleanup at each lead-claude start, one run (one quarantine folder):
  # ~/.claude (review C10 B1), and ~/.config, ~/.local, ~/repos/*/.jj/repo/
  # config.toml (review C10 M1, --lead-dirs), and every git folder below
  # ~/repos (review C11 M1).
  leadClaudeDirSetup = lib.concatStringsSep " " [
    "${pkgs.python3}/bin/python3 -I ${./lead-home-setup.py}"
    "--home /home/lead --lead-dirs"
    "--claude-dir /home/lead/.claude --quarantine /var/lib/lead-quarantine"
    "--lead-uid ${toString leadUid} --lead-gid ${toString leadUid}"
    (lib.optionalString claudeDirSticky "--sticky")
  ];

  # No subuid/subgid ranges: user namespaces with other uids would leave the
  # per-uid nft rules (review C5 M3). egress.nix also drops uids >= 1000
  # that have no role.
  noSubIds = {
    autoSubUidGidRange = false;
    subUidRanges = lib.mkForce [ ];
    subGidRanges = lib.mkForce [ ];
  };

  # Start the lead's Claude in an empty folder (no repo files in cwd), from
  # the root-owned install, with an environment from root-owned files only
  # (review C8 M1, m2).
  # - Start it as root (orb run -u root lead-claude): `orb run -u lead CMD`
  #   runs the lead-writable ~/.bash_profile before CMD, and that file can
  #   replace lead-claude or set any variable. root's profile is root-owned.
  # - setpriv drops to lead; env -i drops every variable (HOME,
  #   CLAUDE_CONFIG_DIR, BASH_ENV, NODE_OPTIONS, LD_PRELOAD, exported
  #   functions, __NIXOS_SET_ENVIRONMENT_DONE); bash --noprofile --norc reads
  #   no lead file; /etc/profile then runs set-environment and extraInit.
  #   Only HOME, USER, LOGNAME (fixed) and TERM, COLORTERM come in.
  # - As lead it runs only with LEAD_CLAUDE_ALLOW_LEAD=1 (the probes). That
  #   guards against habit, not against the lead: such a start already ran
  #   the lead profile.
  lead-claude = pkgs.writeShellApplication {
    name = "lead-claude";
    text = ''
      term=()
      if [ -n "''${TERM:-}" ]; then term+=("TERM=$TERM"); fi
      if [ -n "''${COLORTERM:-}" ]; then term+=("COLORTERM=$COLORTERM"); fi
      # shellcheck disable=SC2016
      start=(${pkgs.coreutils}/bin/env -i HOME=/home/lead USER=lead LOGNAME=lead "''${term[@]}"
        ${pkgs.bashInteractive}/bin/bash --noprofile --norc -c
        '. /etc/profile && ${claudeEnv} && builtin cd ${leadSession} && builtin exec ${systemClaude} --strict-mcp-config "$@"'
        lead-claude "$@")
      case "$(${pkgs.coreutils}/bin/id -u)" in
        0)
          # End every old lead process first (review C9 m4): a daemon from an
          # earlier session has the same uid and could ptrace the new Claude
          # or rewrite its shell snapshot. This stops EVERYTHING that runs as
          # uid lead: a running lead Claude session (and its Bash children),
          # the lead's rex client processes and panes it started from the VM,
          # setsid daemons, `orb run -u lead` shells. It does not stop agent
          # or judge processes (other uids; their rex panes keep running) or
          # root. Not a per-session scope: a scope would not end sessions that
          # started before this unit existed.
          for _ in 1 2 3 4 5; do
            ${pkgs.procps}/bin/pkill -KILL -u ${toString leadUid} || true
            ${pkgs.coreutils}/bin/sleep 0.2
            ${pkgs.procps}/bin/pgrep -u ${toString leadUid} >/dev/null || break
          done
          if ${pkgs.procps}/bin/pgrep -u ${toString leadUid} >/dev/null; then
            echo "lead-claude: lead processes still running, not starting" >&2
            exit 1
          fi
          # Clean ~/.claude, ~/.config, ~/.local and the jj repo configs as
          # root (review C10 B1, M1): only what Claude writes
          # itself stays, the rest goes to the quarantine, skills is made
          # fresh, projects/*/memory and settings go. Fail closed: Claude
          # does not start when this fails.
          if ! ${leadClaudeDirSetup}; then
            echo "lead-claude: cleaning /home/lead/.claude failed, not starting" >&2
            exit 1
          fi
          # Groups: the lead gid and lead-sign only (the signer socket is
          # 0660 root:lead-sign; jj signing and lead-export need it). Not
          # --init-groups (review C9 m3). No caps, no new privileges (no
          # setuid or file-cap wrapper is needed: the lead uses rex, jj, lead-export
          # and the signer over sockets and files only; /run/wrappers holds
          # su, mount, fusermount, newuidmap and the like, none used, and
          # no subuid ranges exist).
          exec ${pkgs.util-linux}/bin/setpriv --reuid=${toString leadUid} --regid=${toString leadUid} \
            --groups=${toString leadUid},lead-sign --inh-caps=-all --bounding-set=-all --no-new-privs \
            -- "''${start[@]}" ;;
        ${toString leadUid})
          if [ "''${LEAD_CLAUDE_ALLOW_LEAD:-}" != 1 ]; then
            echo "lead-claude: start it as root: orb run -m agent-sandbox -u root lead-claude" >&2
            echo "  (orb run -u lead runs the lead-writable ~/.bash_profile first; review C8 M1)" >&2
            exit 1
          fi
          echo "lead-claude: WARNING: started as lead; /home/lead/.claude was NOT cleaned (needs root)" >&2
          exec "''${start[@]}" ;;
        *)
          echo "lead-claude: run as root or lead" >&2
          exit 1 ;;
      esac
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
    # Not created or chowned by NixOS: leadHome and tmpfiles own the home.
    createHome = false;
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
    # Private temp dirs (review C4 M6, C5 m3). The lead one is not a dot
    # folder (review C7 m5).
    "d ${leadTmp} 0700 lead lead -"
    "d ${leadClaudeTmp} 0700 lead lead -"
    "d /home/judge/.tmp 0700 judge judge -"
    # Empty, root-owned start folder for lead-claude (review C5 M2, C6 M1).
    "d ${leadSession} 0555 root root -"
    # /opt holds /opt/claude-code and orbstack-guest (sourced by /etc/profile).
    "d /opt 0755 root root -"
    # Reset modes at each boot (review C5 B1).
    "d /home/lead 0750 root lead -"
    "z /home/lead 0750 root lead -"
    "z /home/judge 0700 judge judge -"
    # ~/.claude (review C10 B1): leadHome makes the folder when missing and
    # lead-claude (root, at each start) owns its content and its skills
    # folder with the rex-team link, so tmpfiles makes no folder or link
    # there (a lead-owned skills folder and a boot-time link would fight the
    # root-owned one). Only the mode is reset at boot, to the value the
    # --claude-dir mode sets, so the two do not disagree.
    (if claudeDirSticky
     then "z /home/lead/.claude 1770 root lead -"
     else "z /home/lead/.claude 0700 lead lead -")
  ];
  system.activationScripts.leadHome = {
    deps = [ "users" "groups" ];
    text = leadHomeSetup;
  };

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
      ${initEnv}
      export REX_AUTOSTART=false
      ${proxyEnv 3129}
      export TMPDIR=${leadTmp} CLAUDE_CODE_TMPDIR=${leadClaudeTmp}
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
      ${initEnv}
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
  # in ~/.claude/skills is made by lead-claude at each start (above).
  environment.etc."lead/skills/rex-team".source = ./lead-skills/rex-team;

  # Managed Claude Code policy for every Claude in this VM. Root-owned. The VM
  # is the sandbox; this keeps prompts on, allows only managed hooks, and
  # makes the Edit tools refuse the files that steer the next session, and
  # allows no MCP servers.
  # Review C10 B1: user, project, local and --settings permission rules and
  # --allowedTools rules are ignored (allowManagedPermissionRulesOnly), no
  # marketplace or --plugin-dir/--agents/--mcp-config side load. Only the
  # role-neutral values live here: this file applies to the lead AND the
  # judge. Limit: one approved Bash call can still write files in the lead
  # home (the Edit deny rules cover the Edit tools only); ~/.claude is
  # cleaned at each lead-claude start (above), other folders are not, and in
  # auto mode a Bash command may run without a prompt (review C5 M2).
  environment.etc."claude-code/managed-settings.json".text = builtins.toJSON {
    allowManagedHooksOnly = true;
    hooks.PreToolUse = [{
      matcher = "Edit|Write|NotebookEdit|MultiEdit";
      hooks = [{ type = "command"; command = writeGuard; }];
    }];
    allowedMcpServers = [ ];
    allowManagedPermissionRulesOnly = true;
    strictKnownMarketplaces = [ ];
    disableSideloadFlags = true;
    disableDeepLinkRegistration = "disable";
    # No auto memory for any Claude in the VM (review C7 M1). The env key
    # covers a Claude that did not get claudeEnv.
    autoMemoryEnabled = false;
    env.CLAUDE_CODE_DISABLE_AUTO_MEMORY = "1";
    env.CLAUDE_CODE_SHELL = bashShell;
    env.SHELL = bashShell;
    # Same values as claudeEnv. Empty strings blank the variables for every
    # tool call. No HOME, TMPDIR, CLAUDE_CODE_TMPDIR (differ per role; see
    # claudeEnv).
    env.PATH = fixedPath;
    env.PYTHONNOUSERSITE = noUserSite;
    env.JJ_CONFIG = "${leadJjConfig}";
    env.GIT_CONFIG_GLOBAL = "${leadGitConfig}";
    # Git pins (C11 judge MAJOR-2); the same values as claudeEnv.
    env.GIT_CONFIG_COUNT = gitPins.GIT_CONFIG_COUNT;
    env.GIT_CONFIG_KEY_0 = gitPins.GIT_CONFIG_KEY_0;
    env.GIT_CONFIG_VALUE_0 = gitPins.GIT_CONFIG_VALUE_0;
    env.GIT_CONFIG_KEY_1 = gitPins.GIT_CONFIG_KEY_1;
    env.GIT_CONFIG_VALUE_1 = gitPins.GIT_CONFIG_VALUE_1;
    env.GIT_CONFIG_KEY_2 = gitPins.GIT_CONFIG_KEY_2;
    env.GIT_CONFIG_VALUE_2 = gitPins.GIT_CONFIG_VALUE_2;
    env.GIT_CONFIG_KEY_3 = gitPins.GIT_CONFIG_KEY_3;
    env.GIT_CONFIG_VALUE_3 = gitPins.GIT_CONFIG_VALUE_3;
    env.GIT_CONFIG_KEY_4 = gitPins.GIT_CONFIG_KEY_4;
    env.GIT_CONFIG_VALUE_4 = gitPins.GIT_CONFIG_VALUE_4;
    env.GIT_PAGER = gitPins.GIT_PAGER;
    env.PAGER = gitPins.PAGER;
    env.BASH_ENV = "";
    env.ENV = "";
    env.LD_PRELOAD = "";
    env.NODE_OPTIONS = "";
    permissions = {
      disableBypassPermissionsMode = "disable";
      # The only allow rule (with allowManagedPermissionRulesOnly no other
      # rule can add one): the judge pane's publish command.
      allow = [ judgePublishRule ];
      deny = [
        # Every dot file and dot folder in HOME: shell, editor and tool
        # startup files (review C7 m5). The rules below stay as a second
        # layer.
        "Edit(~/.*)"
        "Edit(~/.*/**)"
        # Writes through /proc/self/root and the like (review C7 m6).
        "Edit(//proc/**)"
        # /work is agent-writable: agent can swap a file for a symlink into
        # HOME between the check and the write (review C8 M2). The lead uses
        # /work only through the rex-team scripts (fd checks), never through
        # the Edit tools.
        "Edit(//work/**)"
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
