{ config, lib, pkgs, mnemeSource, ... }:

let
  cfg = config.mneme;
  python = lib.getExe pkgs.python3;
  wrapper = name: setup: args: pkgs.writeShellScript name ''
    ${setup}
    exec ${python} -P -B ${lib.escapeShellArgs args} "$@"
  '';
  # The optchat CLI and Claude scripts set their own path.
  # PYTHONPATH must not go into a Claude session.
  daemon = wrapper "optchatd" "export PYTHONPATH=${lib.escapeShellArg "${mnemeSource}"}"
    [ "-m" "optchat.daemon" ];
  home = config.home.homeDirectory;
  log = "${home}/Library/Logs/optchatd.log";
  model = "mlx-community/gemma-4-26b-a4b-it-6bit";
  backupTarget = "${home}/Backups/optchat";
  # A Unix socket, not a TCP port: OrbStack forwards a server in a VM to the
  # Mac localhost, so a sandbox worker could take the port and get the Notes.
  modelSocket = "${home}/.optchat/model.sock";
  optchatConfig = (pkgs.formats.toml { }).generate "optchat-config.toml" ({
    backup.target = backupTarget;
  } // lib.optionalAttrs cfg.localCompactor {
    compactor = {
      base_url = "http://localhost/v1";
      socket = modelSocket;
      inherit model;
      view_bytes = 16000;
      tries = 8;
      target = 400;
    };
  });
  modelServer = pkgs.writeShellScript "mneme-model-server" ''
    export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
    export MLX_VLM_PRELOAD_MODEL=${lib.escapeShellArg model}
    # Only the user may create or open the socket.
    umask 077
    ${pkgs.coreutils}/bin/mkdir -p ${lib.escapeShellArg "${home}/.optchat"}
    ${pkgs.coreutils}/bin/chmod 700 ${lib.escapeShellArg "${home}/.optchat"}
    exec ${pkgs.uv}/bin/uvx --python ${python} --no-python-downloads \
      --exclude-newer 2026-11-28T00:00:00Z --from mlx-vlm==0.7.12 \
      uvicorn mlx_vlm.server:app --uds ${lib.escapeShellArg modelSocket} \
      --log-level warning
  '';
  # Pi with mneme for one session. The extension comes from the store, so a
  # session cannot change it. The session's model provider gets the Briefing.
  piClient = pkgs.writeShellScript "optchat-pi" ''
    exec pi -e ${lib.escapeShellArg "${mnemeSource}/pi/optchat.ts"} --optchat "$@"
  '';
  backupScript = pkgs.writeText "mneme-backup.py" (builtins.readFile ./mneme-backup.py);
  backup = pkgs.writeShellScript "mneme-backup" ''
    exec ${python} -I -B ${backupScript} ${lib.escapeShellArgs [
      home backupTarget "${mnemeSource}" python "/bin/launchctl" "/bin/sleep"
    ]}
  '';
in
{
  options.mneme.localCompactor = lib.mkOption {
    type = lib.types.bool;
    default = true;
    description = ''
      Use the local model Compactor, with its server and the Pi client.
      Without it, optchatd is model-free.
    '';
  };

  config = {
    home.file = lib.mkMerge [
      {
        ".optchat/config.toml".source = optchatConfig;
        ".local/bin/mneme-backup".source = backup;
        ".local/bin/optchat".source = wrapper "optchat" "" [ "${mnemeSource}/bin/optchat" ];
        ".local/bin/optchatd".source = daemon;
        ".local/bin/optchat-claude".source = wrapper "optchat-claude" "" [ "${mnemeSource}/bin/optchat-claude" ];
      }
      (lib.mkIf cfg.localCompactor {
        ".local/bin/mneme-model-server".source = modelServer;
        ".local/bin/optchat-pi".source = piClient;
      })
    ];

    launchd.agents.mneme-backup = {
      enable = true;
      config = {
        ProgramArguments = [ "${backup}" ];
        StartCalendarInterval = [ { Hour = 12; Minute = 30; } ];
        # Time to start optchatd again after a SIGTERM.
        ExitTimeOut = 90;
        StandardOutPath = "${home}/Library/Logs/mneme-backup.log";
        StandardErrorPath = "${home}/Library/Logs/mneme-backup.log";
      };
    };

    launchd.agents.optchatd = {
      enable = true;
      config = {
        ProgramArguments = [ "${daemon}" ];
        RunAtLoad = true;
        KeepAlive = true;
        StandardOutPath = log;
        StandardErrorPath = log;
      };
    };
  };
}
