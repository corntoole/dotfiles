# User services that Homebrew ran before (`brew services`).
{ config, lib, pkgs, ... }:

let
  logs = "${config.home.homeDirectory}/Library/Logs";
in
{
  # Not programs.atuin: that module also writes ~/.config/atuin/config.toml.
  launchd.agents.atuin-daemon = {
    enable = true;
    config = {
      ProgramArguments = [ (lib.getExe pkgs.atuin) "daemon" "start" ];
      RunAtLoad = true;
      KeepAlive = true;
      StandardOutPath = "${logs}/atuin-daemon.log";
      StandardErrorPath = "${logs}/atuin-daemon.log";
    };
  };

  services.ollama = {
    enable = true;
    environmentVariables = {
      OLLAMA_FLASH_ATTENTION = "1";
      OLLAMA_KV_CACHE_TYPE = "q8_0";
    };
  };
  launchd.agents.ollama.config = {
    RunAtLoad = true;
    StandardOutPath = "${logs}/ollama.log";
    StandardErrorPath = "${logs}/ollama.log";
  };
}
