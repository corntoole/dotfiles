{ config, lib, pkgs, mnemeSource, ... }:

let
  python = lib.getExe pkgs.python3;
  wrapper = name: setup: args: pkgs.writeShellScript name ''
    ${setup}
    exec ${python} -P -B ${lib.escapeShellArgs args} "$@"
  '';
  # Only the daemon needs PYTHONPATH (-m). The other scripts set their own path,
  # and PYTHONPATH must not go into a Claude session.
  daemon = wrapper "optchatd" "export PYTHONPATH=${lib.escapeShellArg "${mnemeSource}"}"
    [ "-m" "optchat.daemon" ];
  log = "${config.home.homeDirectory}/Library/Logs/optchatd.log";
in
{
  home.file = {
    ".local/bin/optchat".source = wrapper "optchat" "" [ "${mnemeSource}/bin/optchat" ];
    ".local/bin/optchatd".source = daemon;
    ".local/bin/optchat-claude".source = wrapper "optchat-claude" "" [ "${mnemeSource}/bin/optchat-claude" ];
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
