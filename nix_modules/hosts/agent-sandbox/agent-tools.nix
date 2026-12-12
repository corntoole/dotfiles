# Agent CLIs inside the VM. One-time setup by the user:
#   orb -m agent-sandbox -u agent   # then: agent-install-tools, pi, claude login
# Credentials stay in /home/agent; nothing secret lives in this config.
{ pkgs, ... }:

let
  pins = {
    "@anthropic-ai/claude-code" = "2.1.345";
    "@earendil-works/pi-coding-agent" = "1.9.1";
  };

  pkgLines = pkgs.lib.concatStringsSep "\n"
    (pkgs.lib.mapAttrsToList (n: v: "install_pin ${pkgs.lib.escapeShellArg n} ${pkgs.lib.escapeShellArg v}") pins);

  agent-install-tools = pkgs.writeShellApplication {
    name = "agent-install-tools";
    runtimeInputs = [ pkgs.nodejs_22 pkgs.coreutils pkgs.jq ];
    text = ''
      if [ "$(id -u)" != 501 ]; then
        echo "agent-install-tools: run as the agent user (uid 501), not uid $(id -u)" >&2
        exit 1
      fi
      : "''${NPM_CONFIG_PREFIX:=/home/agent/.npm-global}"
      export NPM_CONFIG_PREFIX

      installed_version() {
        local f="$NPM_CONFIG_PREFIX/lib/node_modules/$1/package.json"
        if [ -r "$f" ]; then jq -r .version "$f"; fi
      }

      install_pin() {
        local name=$1 want=$2 have
        have=$(installed_version "$name")
        if [ "$have" = "$want" ]; then
          echo "$name@$want already installed, skipping"
        else
          npm install -g --no-fund --no-audit "$name@$want"
        fi
      }

      ${pkgLines}

      echo "Installed versions:"
      for n in ${pkgs.lib.escapeShellArgs (builtins.attrNames pins)}; do
        echo "  $n $(installed_version "$n")"
      done
    '';
  };
in
{
  environment.systemPackages = [ agent-install-tools ];
}
