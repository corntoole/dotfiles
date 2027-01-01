{ config, lib, pkgs, mnemeSource, ... }:

let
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
  optchatConfig = (pkgs.formats.toml { }).generate "optchat-config.toml" {
    compactor = {
      base_url = "http://127.0.0.1:8765/v1";
      inherit model;
      view_bytes = 16000;
      tries = 8;
      target = 400;
    };
    backup.target = backupTarget;
  };
  modelServer = pkgs.writeShellScript "mneme-model-server" ''
    export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
    exec ${pkgs.uv}/bin/uvx --python ${python} --no-python-downloads \
      --exclude-newer 2026-11-28T00:00:00Z --from mlx-vlm==0.7.12 \
      mlx_vlm.server --model ${lib.escapeShellArg model} --host 127.0.0.1 \
      --port 8765 --log-level WARNING
  '';
  backupScript = pkgs.writeText "mneme-backup.py" (builtins.readFile ./mneme-backup.py);
  backup = pkgs.writeShellScript "mneme-backup" ''
    exec ${python} -I -B ${backupScript} ${lib.escapeShellArgs [
      home backupTarget "${mnemeSource}" python "/bin/launchctl" "/bin/sleep"
    ]}
  '';
in
{
  home.file = {
    ".optchat/config.toml".source = optchatConfig;
    ".local/bin/mneme-model-server".source = modelServer;
    ".local/bin/mneme-backup".source = backup;
    ".local/bin/optchat".source = wrapper "optchat" "" [ "${mnemeSource}/bin/optchat" ];
    ".local/bin/optchatd".source = daemon;
    ".local/bin/optchat-claude".source = wrapper "optchat-claude" "" [ "${mnemeSource}/bin/optchat-claude" ];
  };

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
}
